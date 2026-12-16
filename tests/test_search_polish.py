def test_financing_dealer_rejected_while_for_sale_or_rent_passes():
    import dumptruck_safety

    # Truck dealership financing post MUST be rejected
    dealer_post = (
        "20CBM DUMP TRUCK AVAILABLE! Brand New Unit | Low Down Payment | "
        "Flexible Financing Terms | In-house Financing Available | Message us today!"
    )
    ok, reason = dumptruck_safety.heuristic_screen_post(dealer_post)
    assert ok is False
    assert "sale" in reason.lower()

    # Genuine "FOR SALE OR FOR RENT" post MUST still pass (contains explicit rental offer!)
    both_post = "FOR SALE OR FOR RENT Howo A7 10 wheeler 20cbm dump truck Bulacan NCR"
    ok2, _ = dumptruck_safety.heuristic_screen_post(both_post)
    assert ok2 is True


def test_offtopic_parts_buy_n_sell_dropside_groups_rejected():
    import dumptruck_safety

    for bad in (
        "ALL PARTS FOR HEAVY EQUIPMENT AND ENGINE",
        "HEAVY EQUIPMENT BUY N SELL METRO MANILA",
        "10 wheeler Cargo Truck (Dropside) For Rent",
        "10-wheeler trucks for sale",
        "Trucks and Heavy Equipment for Sale (Philippines)",
    ):
        ok, _ = dumptruck_safety.is_relevant_dumptruck_group(bad)
        assert ok is False, f"Expected reject for noise group: {bad}"

    ok_good, _ = dumptruck_safety.is_relevant_dumptruck_group("Dump Truck Rental Philippines")
    assert ok_good is True


def test_ph_phone_normalization_and_same_fleet_dedupe():
    import dumptruck_agent

    assert dumptruck_agent._normalize_ph_phone("0969-057-5027") == "09690575027"
    assert dumptruck_agent._normalize_ph_phone("+63 969 057 5027") == "09690575027"

    rows: list[dict[str, str]] = []
    assert dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "Angelle Fuentes",
            "Author_Profile_URL": "https://www.facebook.com/profile.php?id=100039233162146",
            "Phone_Number": "0969-057-5027",
            "Truck_Capacity_CBM": "20-26",
        },
    ) is True
    # Different FB account with same PH phone number MUST be deduplicated!
    assert dumptruck_agent.merge_lead(
        rows,
        {
            "Operator_Name": "RAA Hauling & Heavy Equipment Rental",
            "Author_Profile_URL": "https://www.facebook.com/profile.php?id=61570969534261",
            "Phone_Number": "+63 969 057 5027",
            "Truck_Capacity_CBM": "20-26",
        },
    ) is False
    assert len(rows) == 1


def test_lf_post_detection_and_yield_weighted_group_rotation():
    import dumptruck_agent
    import dumptruck_safety

    assert dumptruck_safety.is_looking_for_dumptruck_post(
        "Looking For 10W 18 CBM DUMP TRUCK ASAP Bulacan project", "Dump Truck Rental Philippines"
    ) is True
    assert dumptruck_safety.is_looking_for_dumptruck_post(
        "FOR RENT: 10 wheeler 20cbm dump truck available Bulacan", "Dump Truck Rental Philippines"
    ) is False

    groups = [
        {"Group_ID": "g_cold", "Group_Name": "Cold Group", "Matching_Posts_Found": "0"},
        {"Group_ID": "g_hot", "Group_Name": "Hot Dump Truck Group", "Matching_Posts_Found": "3"},
        {"Group_ID": "g_fresh", "Group_Name": "Fresh Group", "Matching_Posts_Found": "0"},
    ]
    state = {"group_zero_streaks": {"g_cold": 5, "g_hot": 0, "g_fresh": 1}, "group_cycle_counter": 0}
    picked = dumptruck_agent.select_groups_for_scan(groups, state, max_groups=2)
    ids = [g["Group_ID"] for g in picked]
    # Proven high-yield group MUST come first and g_cold (streak=5) MUST be cooled down on cycle 1
    assert ids[0] == "g_hot"
    assert "g_cold" not in ids


def test_live_run_fixes_driver_group_clean_name_profile_tid_and_stale_claims(tmp_path):
    import dumptruck_agent
    import dumptruck_safety
    import dumptruck_state

    # 1. Driver community group excluded
    ok_drv, _ = dumptruck_safety.is_relevant_dumptruck_group("samahan ng dumptruck driver 10/12 weler")
    assert ok_drv is False

    # 2. Clean scraped Facebook Page name strips trailing quotes/dots
    assert dumptruck_agent._clean_operator_name('HEAVY Equipment/dump TRUCK Rental"".') == "HEAVY Equipment/dump TRUCK Rental"
    assert dumptruck_agent._clean_operator_name("  “Luzon Hauling.”  ") == "Luzon Hauling"

    # 3. Numeric profile ID fallback for Tier-2 Messenger chat links
    assert dumptruck_agent._extract_numeric_profile_id("https://www.facebook.com/profile.php?id=61594342214060") == "61594342214060"
    assert dumptruck_agent._extract_numeric_profile_id("https://www.facebook.com/groups/123/user/100069223932204/") == "100069223932204"

    # 4. Account label tag in Notes is clean and idempotent
    tagged = dumptruck_agent._tag_notes_with_account("Qualified (high): HOWO 10W", "fb-account-2")
    assert tagged.startswith("[via fb-account-2]")
    assert dumptruck_agent._tag_notes_with_account(tagged, "fb-account-2").count("[via ") == 1

    # 5. Stale Pending claim released while Contacted claim stays protected
    csv_path = tmp_path / "leads.csv"
    st_path = tmp_path / "state.json"
    row_pending = {"Operator_Name": "Ando Dee P. Ramos", "Author_Profile_URL": "https://www.facebook.com/profile.php?id=100069223932204", "Outreach_Status": "Pending"}
    row_done = {"Operator_Name": "Andi To Sales Rental", "Author_Profile_URL": "https://www.facebook.com/profile.php?id=61594342214060", "Outreach_Status": "Contacted"}
    dumptruck_agent.save_leads_csv(csv_path, [row_pending, row_done])
    st = dumptruck_state.load_state(st_path)
    pk_pending = dumptruck_agent._make_post_key(row_pending)
    pk_done = dumptruck_agent._make_post_key(row_done)
    dumptruck_state.claim_post_engagement(st, pk_pending, "dm")
    dumptruck_state.claim_post_engagement(st, pk_done, "dm")
    dumptruck_state.save_state(st, st_path)

    released = dumptruck_agent.release_stale_pending_claims(csv_path, st_path)
    assert released == 1
    st2 = dumptruck_state.load_state(st_path)
    assert not dumptruck_state.is_post_claimed(st2, pk_pending, "dm")
    assert dumptruck_state.is_post_claimed(st2, pk_done, "dm")

