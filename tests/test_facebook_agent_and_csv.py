import asyncio
from pathlib import Path


def test_seed_groups_and_csv_merge_dedupes(tmp_path: Path):
    import dumptruck_agent

    seed_txt = tmp_path / "groups.txt"
    seed_txt.write_text(
        "# comment\n"
        "QUERY: 18 cbm dump truck for rent\n"
        "QUERY: howo dump truck philippines\n"
        "https://m.facebook.com/groups/dumptruckph/?ref=share\n"
        "https://www.facebook.com/groups/1234567890/\n",
        encoding="utf-8",
    )
    urls, queries = dumptruck_agent.load_seed_groups_and_queries(seed_txt)
    assert len(queries) == 2
    assert len(urls) == 2

    existing = [
        {
            "Group_ID": "dumptruckph",
            "Group_Name": "Dump Truck PH",
            "Group_URL": "https://www.facebook.com/groups/dumptruckph/",
            "Source": "seed",
            "Member_Count": "12K",
            "Privacy": "Public",
            "Status": "Active",
            "Last_Scanned": "2026-12-13",
            "Matching_Posts_Found": "4",
            "Notes": "",
        }
    ]
    discovered = [
        {"Group_URL": "https://www.facebook.com/groups/dumptruckph/?ref=pages", "Group_Name": "Dump Truck PH", "Source": "search"},
        {"Group_URL": "https://www.facebook.com/groups/999888777/", "Group_Name": "18 CBM Hauling Luzon", "Source": "joined"},
    ]
    merged, added = dumptruck_agent.merge_groups(existing, discovered)
    assert added == 1
    assert len(merged) == 2
    # Preserved existing scan metadata
    first = [g for g in merged if g["Group_ID"] == "dumptruckph"][0]
    assert first["Last_Scanned"] == "2026-12-13"
    assert first["Matching_Posts_Found"] == "4"

    csv_path = tmp_path / "facebook_groups.csv"
    dumptruck_agent.save_groups_csv(csv_path, merged)
    reloaded = dumptruck_agent.load_groups_csv(csv_path)
    assert len(reloaded) == 2
    assert reloaded[1]["Group_ID"] == "999888777"


def test_lead_merge_thread_allowlist_and_quote_application(tmp_path: Path):
    import dumptruck_agent

    rows = []
    added1 = dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "Juan Dela Cruz Trucking",
            "Group_Name": "Dump Truck PH",
            "Group_URL": "https://www.facebook.com/groups/dumptruckph/",
            "Post_URL": "https://www.facebook.com/groups/dumptruckph/posts/111222/?__cft__=abc",
            "Author_Profile_URL": "https://www.facebook.com/juandelacruztrucking",
            "Truck_Capacity_CBM": "18",
            "Truck_Type": "HOWO 10W",
            "Location": "Pampanga",
            "Post_Snippet": "FOR RENT 18cbm HOWO dump truck Pampanga",
        },
    )
    assert added1 is True
    assert len(rows) == 1
    assert rows[0]["Rank"] == "1"
    assert rows[0]["Outreach_Status"] == "Pending"

    # Duplicate normalized Post_URL must be rejected
    added_dup = dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "Juan Dela Cruz Trucking",
            "Post_URL": "https://m.facebook.com/groups/dumptruckph/posts/111222",
        },
    )
    assert added_dup is False
    assert len(rows) == 1

    # Strict Messenger thread allowlist: unmatched personal friend must return None
    state = {"thread_to_lead": {"1000555666777": "Juan Dela Cruz Trucking"}}
    assert dumptruck_agent.match_thread_to_lead("9999999999", "Tita Maria", rows, state) is None
    matched = dumptruck_agent.match_thread_to_lead("1000555666777", "Juan Dela Cruz", rows, state)
    assert matched is not None
    assert matched["Operator_Name"] == "Juan Dela Cruz Trucking"

    # Apply extracted PHP quote non-destructively
    changed = dumptruck_agent.apply_extracted_quote(
        matched,
        {
            "Rate_PHP_Per_Month": "185000",
            "Driver_Included": "Yes",
            "Fuel_Included": "No",
            "Unit_Count": "5",
            "Phone_Number": "0917-111-2222",
        },
    )
    assert changed is True
    assert matched["Rate_PHP_Per_Month"] == "185000"
    assert matched["Outreach_Status"] == "Quoted"
    assert dumptruck_agent.missing_quote_fields(matched) == []

    csv_path = tmp_path / "dumptruck_shortlist.csv"
    dumptruck_agent.save_leads_csv(csv_path, rows)
    reloaded = dumptruck_agent.load_leads_csv(csv_path)
    assert len(reloaded) == 1
    assert reloaded[0]["Rate_PHP_Per_Month"] == "185000"


def test_missing_quote_fields_detects_gaps():
    import dumptruck_agent

    row = {
        "Truck_Capacity_CBM": "18",
        "Rate_PHP_Per_Month": "180000",
        "Rate_PHP_Per_Day": "",
        "Rate_PHP_Per_Trip": "",
        "Rate_PHP_Per_CBM": "",
        "Driver_Included": "",
        "Fuel_Included": "",
        "Unit_Count": "",
        "Location": "Bulacan",
    }
    missing = dumptruck_agent.missing_quote_fields(row)
    assert "Driver_Included" in missing
    assert "Fuel_Included" in missing
    assert "Unit_Count" in missing
    assert "Rate" not in missing
    assert "Location" not in missing


def test_checkpoint_url_gate_sets_24h_lock(tmp_path: Path):
    import dumptruck_agent
    import dumptruck_state

    st_path = tmp_path / "state.json"
    st = dumptruck_state.load_state(st_path)
    gate = dumptruck_agent._handle_fb_gate(
        st,
        "https://www.facebook.com/checkpoint/12345/",
        page_text="",
        context="search",
        state_path=st_path,
    )
    assert gate == "checkpoint"
    reloaded = dumptruck_state.load_state(st_path)
    assert reloaded["pause_reason"] == "facebook_checkpoint"
    assert dumptruck_state.clear_cooldown_safe(reloaded, force=False)[0] is False


def test_engage_dry_run_skips_claiming_and_does_not_mark_sent(tmp_path: Path, monkeypatch):
    import argparse
    import dumptruck_agent

    leads_csv = tmp_path / "dumptruck_shortlist.csv"
    dumptruck_agent.save_leads_csv(
        leads_csv,
        [
            {
                "Rank": "1",
                "Operator_Name": "Solid Hauling PH",
                "Group_Name": "Dump Truck Rental PH",
                "Group_URL": "https://www.facebook.com/groups/dumptruckph/",
                "Post_URL": "https://www.facebook.com/groups/dumptruckph/posts/555666",
                "Author_Profile_URL": "https://www.facebook.com/solidhaulingph",
                "Truck_Capacity_CBM": "18",
                "Location": "Cavite",
                "Outreach_Status": "Pending",
                "Comment_Status": "Pending",
                "DM_Status": "Pending",
                "Post_Snippet": "FOR RENT 18cbm HOWO dump truck Cavite",
            }
        ],
    )
    st_path = tmp_path / "state.json"
    lock_path = tmp_path / "fb.lock"

    # Dry-run with --preview-only should work cleanly offline without touching Chrome
    args = argparse.Namespace(
        port=9227,
        profile_dir="",
        csv=str(leads_csv),
        state_path=str(st_path),
        lock_path=str(lock_path),
        operator="",
        mode="both",
        limit=1,
        daily_cap=5,
        delay=0.0,
        backend="qwen",
        no_llm=True,
        send=False,
        yes=False,
        preview_only=True,
        ignore_pause=True,
    )
    res = asyncio.run(dumptruck_agent.run_engage(args))
    assert res["previewed"] == 1
    assert res["sent"] == 0
    reloaded = dumptruck_agent.load_leads_csv(leads_csv)
    assert reloaded[0]["Outreach_Status"] == "Pending"


def test_normalize_scraped_post_extracts_user_id_and_pcb_post_url():
    import dumptruck_agent

    post = dumptruck_agent.normalize_scraped_post(
        {
            "post_url": "",
            "pcb_id": "1119697484347215",
            "group_url": "https://www.facebook.com/groups/2616725838378974/?__cft__=abc",
            "group_name": "DUMP TRUCK OWNER HAULING/RENTAL",
            "author_name": "Renz Quizon",
            "author_profile_url": "https://www.facebook.com/groups/2616725838378974/user/100089209225832/?__cft__=xyz",
            "post_text": "FOR RENT 10 wheeler 18cbm HOWO dump truck 13k/day",
        }
    )
    assert post["post_url"] == "https://www.facebook.com/groups/2616725838378974/posts/1119697484347215"
    assert post["author_profile_url"] == "https://www.facebook.com/profile.php?id=100089209225832"
    assert post["profile_uid"] == "100089209225832"
    # Cold uncontacted lead must NOT pre-populate Messenger_Thread_ID (opens profile -> Message button instead)
    assert post["messenger_thread_id"] == ""

