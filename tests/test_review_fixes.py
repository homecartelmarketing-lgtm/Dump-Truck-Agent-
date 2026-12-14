import argparse
import asyncio
import json
from pathlib import Path


# Finding #1: run_inbox must attribute sender (me vs them), ignore own DMs, and never poison CSV quotes
def test_inbox_ignores_own_dm_and_does_not_corrupt_quotes(tmp_path: Path):
    import dumptruck_agent
    import dumptruck_state

    lead = {
        "Rank": "1",
        "Operator_Name": "Kuya Ben Trucking",
        "Messenger_Thread_ID": "1000998877",
        "Truck_Capacity_CBM": "18",
        "Location": "Pampanga",
        "Driver_Included": "",
        "Fuel_Included": "",
        "Rate_PHP_Per_Month": "",
        "Rate_PHP_Per_Day": "",
        "Rate_PHP_Per_Trip": "",
        "Rate_PHP_Per_CBM": "",
        "Unit_Count": "",
        "Outreach_Status": "Contacted",
    }
    state = dumptruck_state.load_state(tmp_path / "state.json")

    # Conversation contains ONLY our own DM template asking about "wet lease or bare unit (dry lease)"
    own_only_msgs = [
        {
            "sender": "me",
            "text": "Hi po! Kasama na po ba driver at diesel (wet lease) or bare unit lang (dry lease)?",
        },
        {"sender": "meta", "text": "Delivered"},
    ]
    res = dumptruck_agent.evaluate_inbox_thread(
        lead=lead,
        thread_id="1000998877",
        messages=own_only_msgs,
        attachments=[],
        state=state,
        today="2026-12-14",
        use_llm=False,
    )
    assert res["should_reply"] is False
    assert res["quote_updated"] is False
    assert lead["Driver_Included"] == ""
    assert lead["Fuel_Included"] == ""

    # Now operator replies with real rate -> should extract ONLY from "them" bubble and reply once
    inbound_msgs = own_only_msgs + [
        {"sender": "them", "text": "180000/month po bare, 5 units available sa Pampanga"}
    ]
    res2 = dumptruck_agent.evaluate_inbox_thread(
        lead=lead,
        thread_id="1000998877",
        messages=inbound_msgs,
        attachments=[],
        state=state,
        today="2026-12-14",
        use_llm=False,
    )
    assert res2["quote_updated"] is True
    assert lead["Rate_PHP_Per_Month"] == "180000"
    assert lead["Driver_Included"] == "No"
    assert lead["Fuel_Included"] == "No"
    assert lead["Unit_Count"] == "5"
    assert res2["should_reply"] is False  # All fields complete now!

    # Re-evaluating the same thread after we reply must NOT re-trigger
    after_reply = inbound_msgs + [{"sender": "me", "text": "Salamat po!"}]
    res3 = dumptruck_agent.evaluate_inbox_thread(
        lead=lead,
        thread_id="1000998877",
        messages=after_reply,
        attachments=[],
        state=state,
        today="2026-12-14",
        use_llm=False,
    )
    assert res3["should_reply"] is False


# Finding #2: strict thread allowlist rejects single-word collision and Pending leads
def test_thread_allowlist_rejects_pending_and_single_token_personal_chat():
    import dumptruck_agent

    rows = [
        {"Operator_Name": "Juan Hauling", "Outreach_Status": "Contacted", "Messenger_Thread_ID": ""},
        {"Operator_Name": "Reyes Trucking Services", "Outreach_Status": "Pending", "Messenger_Thread_ID": ""},
        {"Operator_Name": "Pedro Santos Heavy Equipment", "Outreach_Status": "Contacted", "Messenger_Thread_ID": ""},
    ]
    state = {"thread_to_lead": {}}

    # Personal friend "Juan" must NOT match "Juan Hauling" (single generic token)
    assert dumptruck_agent.match_thread_to_lead("555111222", "Juan", rows, state) is None
    # Pending lead must NOT be matched by display name (never contacted yet!)
    assert dumptruck_agent.match_thread_to_lead("555333444", "Reyes Trucking Services", rows, state) is None
    # Contacted lead with exact full name or >=2 distinct non-stopword tokens matches
    matched = dumptruck_agent.match_thread_to_lead("555999000", "Pedro Santos", rows, state)
    assert matched is not None
    assert matched["Operator_Name"] == "Pedro Santos Heavy Equipment"


# Finding #3: heuristic_screen_post Taglish & edge-case screening
def test_heuristic_screen_post_edge_cases():
    import dumptruck_safety

    # LF without colon/dash and "Need 18cbm dump truck" must be rejected
    assert dumptruck_safety.heuristic_screen_post("LF 18cbm dump truck for rent Bulacan ASAP")[0] is False
    assert dumptruck_safety.heuristic_screen_post("Need 18cbm dump truck for hauling project Pampanga")[0] is False

    # Genuine owner saying "looking for direct project" must be ACCEPTED
    assert dumptruck_safety.heuristic_screen_post(
        "FOR RENT: 6 units 18cbm HOWO dump truck available, looking for direct project / hauling contract Luzon."
    )[0] is True

    # Rental post mentioning "no need driver" or "if you need driver" must NOT be rejected as hiring ad
    assert dumptruck_safety.heuristic_screen_post(
        "18 CBM dump truck for rent bare unit (no need driver, or if you need driver +1500/day)."
    )[0] is True

    # "FOR SALE ONLY, NOT FOR RENT" must be rejected!
    assert dumptruck_safety.heuristic_screen_post(
        "FOR SALE ONLY, NOT FOR RENT: Brand new HOWO 18cbm dump truck 2026 model."
    )[0] is False

    # Non-dump-truck 18 CBM concrete mixer must NOT be auto-accepted as True
    res_mixer = dumptruck_safety.heuristic_screen_post("18 cbm concrete mixer for rent Pampanga")
    assert res_mixer[0] is not True

    # English word "parent" must not trigger "pa-rent"; Tagalog "arkila" should trigger rental
    assert dumptruck_safety.heuristic_screen_post("Our parent company bought 18cbm dump trucks for internal use")[0] is not True
    assert dumptruck_safety.heuristic_screen_post("Pa-arkila 18bm dump truck 10W available Bulacan")[0] is True


# Finding #4: PHP quote regex handles unformatted monthly, spaced slashes, bare, w/ driver & diesel, and validates LLM output
def test_extract_quote_edge_cases_and_llm_validation(monkeypatch):
    import dumptruck_llm

    q1 = dumptruck_llm.extract_quote_regex("180000/month bare po, 4 units 18cbm")
    assert q1["Rate_PHP_Per_Month"] == "180000"
    assert q1["Driver_Included"] == "No"
    assert q1["Fuel_Included"] == "No"

    q2 = dumptruck_llm.extract_quote_regex("180k / month or P8,500 / day or ₱3,200 / trip, with driver & diesel included")
    assert q2["Rate_PHP_Per_Month"] == "180000"
    assert q2["Rate_PHP_Per_Day"] == "8500"
    assert q2["Rate_PHP_Per_Trip"] == "3200"
    assert q2["Driver_Included"] == "Yes"
    assert q2["Fuel_Included"] == "Yes"

    q3 = dumptruck_llm.extract_quote_regex("w/ driver and diesel, 9k / day")
    assert q3["Rate_PHP_Per_Day"] == "9000"
    assert q3["Driver_Included"] == "Yes"
    assert q3["Fuel_Included"] == "Yes"

    # LLM returning junk strings ("N/A", "unknown", "18 CBM") must NOT pollute rate or Yes/No fields
    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"Rate_PHP_Per_Month": "N/A", "Rate_PHP_Per_Day": "18 CBM", "Driver_Included": "unknown", "Fuel_Included": "maybe"}',
    )
    q4 = dumptruck_llm.extract_quote_from_text("PM for price po", use_llm=True)
    assert q4["Rate_PHP_Per_Month"] == ""
    assert q4["Rate_PHP_Per_Day"] == ""
    assert q4["Driver_Included"] == ""
    assert q4["Fuel_Included"] == ""


# Finding #5: qualify_post stringified "false" & <15 CBM rejection; merge_lead preserves blank capacity
def test_qualify_post_string_false_and_small_cbm_rejection(monkeypatch):
    import dumptruck_agent
    import dumptruck_llm

    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": "false", "confidence": "high", "capacity_cbm": "18", "reason": "not renting"}',
    )
    res = dumptruck_llm.qualify_post(
        {"post_text": "HOWO 10 wheeler dump truck available Luzon", "group_name": "Dump Truck PH"},
        use_llm=True,
    )
    assert res["qualified"] is False

    # LLM claiming qualified=true on a 12 CBM truck must be rejected
    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": true, "confidence": "high", "capacity_cbm": "12", "reason": "12 cbm truck"}',
    )
    res_small = dumptruck_llm.qualify_post(
        {"post_text": "Dump truck for rent Luzon", "group_name": "Dump Truck PH"},
        use_llm=True,
    )
    assert res_small["qualified"] is False

    # merge_lead must NOT invent "18" when Truck_Capacity_CBM is blank
    rows = []
    dumptruck_agent.merge_lead(
        rows,
        {"Operator_Name": "Unconfirmed Cap Fleet", "Post_URL": "https://www.facebook.com/groups/g/posts/99", "Truck_Capacity_CBM": ""},
    )
    assert rows[0]["Truck_Capacity_CBM"] == ""
    assert "Truck_Capacity_CBM" in dumptruck_agent.missing_quote_fields(rows[0])


# Finding #6 & #7: checkpoint cooldown blocks discover/inbox/drive/auto; blank operator rejected; post_key unique
def test_checkpoint_blocks_dry_runs_and_reply_rejects_empty_operator(tmp_path: Path, monkeypatch):
    import dumptruck_agent
    import dumptruck_jobs
    import dumptruck_state

    def _forbid_chrome(*a, **kw):
        raise AssertionError("Must not launch or touch Chrome during checkpoint cooldown")

    monkeypatch.setattr(dumptruck_agent, "ensure_chrome_online", _forbid_chrome)
    monkeypatch.setattr(dumptruck_agent, "get_active_tab", _forbid_chrome)

    st_path = tmp_path / "data" / "dumptruck_state.json"
    st = dumptruck_state.load_state(st_path)
    dumptruck_state.set_cooldown(st, minutes=1440, reason="facebook_checkpoint")
    dumptruck_state.save_state(st, st_path)

    # discover-groups must stop immediately on facebook_checkpoint without touching Chrome
    added, stop = asyncio.run(
        dumptruck_agent.run_discover_groups(
            argparse.Namespace(
                port=9227,
                profile_dir="",
                groups_csv=str(tmp_path / "facebook_groups.csv"),
                groups_txt=str(tmp_path / "groups.txt"),
                state_path=str(st_path),
                lock_path=str(tmp_path / "data" / "fb.lock"),
                base_dir=str(tmp_path),
                max_queries=1,
                scrolls=1,
                no_joined=True,
                seed_only=False,
            )
        )
    )
    assert added == 0
    assert "checkpoint" in stop

    # dry-run drive must ALSO skip on protected facebook_checkpoint
    snap = dumptruck_jobs.run_drive(
        argparse.Namespace(
            base_dir=str(tmp_path),
            port=9227,
            profile_dir="",
            send=False,
            min_pending=5,
            batch=1,
            daily_cap=5,
            delay=0.0,
            max_groups=1,
            mode="both",
            backend="qwen",
            no_llm=True,
            ignore_pause=False,
        )
    )
    assert snap["skipped"] is True
    assert "checkpoint" in snap["stop"]

    # run_reply must reject blank --operator
    rc = asyncio.run(
        dumptruck_agent.run_reply(
            argparse.Namespace(
                port=9227,
                profile_dir="",
                csv=str(tmp_path / "dumptruck_shortlist.csv"),
                state_path=str(st_path),
                lock_path=str(tmp_path / "data" / "fb.lock"),
                base_dir=str(tmp_path),
                operator="   ",
                message="Hello po, available pa po ba?",
                send=False,
                ignore_pause=True,
            )
        )
    )
    assert rc == 1

    # Unique post_key fallback prevents collision for two anonymous "Facebook Operator" rows
    k1 = dumptruck_agent._make_post_key({"Operator_Name": "Facebook Operator", "Group_URL": "g1", "Post_Snippet": "Post A"})
    k2 = dumptruck_agent._make_post_key({"Operator_Name": "Facebook Operator", "Group_URL": "g1", "Post_Snippet": "Post B"})
    assert k1 != k2


# Finding #8: null-valued JSON state fields and NUL bytes in CSV recover cleanly without crashing
def test_state_null_types_and_corrupt_csv_recovery(tmp_path: Path):
    import dumptruck_agent
    import dumptruck_state

    st_path = tmp_path / "dumptruck_state.json"
    st_path.write_text(
        json.dumps(
            {
                "claimed_posts": None,
                "needs_human": "not-a-list",
                "pause_until": "corrupt-float",
                "keyword_index": "bad-int",
                "thread_to_lead": [],
            }
        ),
        encoding="utf-8",
    )
    st = dumptruck_state.load_state(st_path)
    assert isinstance(st["claimed_posts"], dict)
    assert isinstance(st["needs_human"], list)
    assert isinstance(st["pause_until"], float)
    assert isinstance(st["keyword_index"], int)
    assert isinstance(st["thread_to_lead"], dict)
    assert dumptruck_state.is_cooldown_active(st)[0] is False
    assert dumptruck_state.claim_post_engagement(st, "p1", "comment") is True

    # CSV containing torn bytes and NUL characters must load cleanly
    bad_csv = tmp_path / "dumptruck_shortlist.csv"
    bad_csv.write_bytes(b"Rank,Operator_Name,Outreach_Status\n1,Good\x00Fleet\xff,Pending\n")
    rows = dumptruck_agent.load_leads_csv(bad_csv)
    assert len(rows) == 1
    assert "GoodFleet" in rows[0]["Operator_Name"]
