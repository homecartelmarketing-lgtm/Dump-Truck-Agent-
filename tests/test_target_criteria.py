from pathlib import Path


def test_wing_type_hard_rejected_and_18cbm_plus_accepted():
    import dumptruck_safety

    # MUST REJECT any wing-type / wing van even if 10 wheeler & 18+ cbm & cheap
    for bad in (
        "FOR RENT: 10 wheeler wing van 20cbm available 12k/day Pampanga",
        "Available 10W wing type truck for rent 18cbm P13,000/day Bulacan",
        "For rent HOWO 10 wheeler wingbody 22 cbm ready to deploy",
        "10 wheeler closed van / wing-type hauling 14k/day",
    ):
        ok, reason = dumptruck_safety.heuristic_screen_post(bad)
        assert ok is False, f"Expected wing-type reject for: {bad}"
        assert "wing" in reason.lower() or "van" in reason.lower()

    # MUST REJECT < 18 CBM (e.g., 16 cbm, 17 cbm, 14 cbm)
    ok_16, reason_16 = dumptruck_safety.heuristic_screen_post(
        "FOR RENT: 10 wheeler 16cbm dump truck available P12,000/day Cavite"
    )
    assert ok_16 is False
    assert "18" in reason_16 or "capacity" in reason_16.lower() or "small" in reason_16.lower()

    # MUST ACCEPT >= 18 CBM (18 CBM, 20 CBM, 22 CBM, 24 CBM) 10-wheeler dump truck for rent
    for good in (
        "FOR RENT: HOWO 10 wheeler 20cbm dump truck P13,500/day Pampanga",
        "Available 22bm 10W dump truck for rent 14k/day Bulacan",
        "Pa-arkila 24 cbm dump truck 10 wheeler 15k/day Cavite",
        "FOR RENT 18cbm 10 wheeler dump truck P12,000/day",
    ):
        ok, _ = dumptruck_safety.heuristic_screen_post(good)
        assert ok is True, f"Expected accept for >=18 CBM dump truck: {good}"

    # Rhetorical supplier hook ("FOR RENT! Naghahanap ng dump truck?") must NOT be falsely rejected as renter LF
    ok_rhet, _ = dumptruck_safety.heuristic_screen_post(
        "HEAVY EQUIPMENT FOR RENT! Naghahanap ng 10 wheeler dump truck? Ready to work!"
    )
    assert ok_rhet is not False
    ok_lf, _ = dumptruck_safety.heuristic_screen_post(
        "Naghahanap po ng 18cbm dump truck for rent sa Bulacan ASAP"
    )
    assert ok_lf is False


def test_grade_rental_lead_ranks_bigger_cbm_under_15k_highest():
    import dumptruck_agent

    # > 18 CBM and <= 15,000 PHP -> tier1_best (highest priority!)
    g_best = dumptruck_agent.grade_rental_lead(
        {"Truck_Capacity_CBM": "22", "Rate_PHP_Per_Day": "13500", "Truck_Type": "HOWO 10W"}
    )
    assert g_best["tier"] == "tier1_best"
    assert g_best["within_budget"] is True
    assert g_best["effective_rate_php"] == 13500

    # Exactly 18 CBM at exactly 15,000 PHP -> on_target
    g_ok = dumptruck_agent.grade_rental_lead(
        {"Truck_Capacity_CBM": "18", "Rate_PHP_Per_Day": "15000", "Truck_Type": "Shacman 10W"}
    )
    assert g_ok["tier"] == "on_target"
    assert g_ok["within_budget"] is True

    # > 15,000 PHP -> negotiate (keep lead, ask for <= 15k!)
    g_high = dumptruck_agent.grade_rental_lead(
        {"Truck_Capacity_CBM": "20", "Rate_PHP_Per_Day": "18500", "Truck_Type": "HOWO 10W"}
    )
    assert g_high["tier"] == "negotiate"
    assert g_high["within_budget"] is False


def test_qualify_post_rejects_under_18cbm_and_wing_type_from_llm(monkeypatch):
    import dumptruck_llm

    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": true, "confidence": "high", "capacity_cbm": "16", "truck_type": "HOWO 10W", "reason": "16cbm"}',
    )
    res16 = dumptruck_llm.qualify_post(
        {"post_text": "10 wheeler dump truck for rent Bulacan", "group_name": "Dump Truck PH"},
        use_llm=True,
    )
    assert res16["qualified"] is False

    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": true, "confidence": "high", "capacity_cbm": "20", "truck_type": "Isuzu 10W Wing Van", "reason": "wing"}',
    )
    res_wing = dumptruck_llm.qualify_post(
        {"post_text": "10 wheeler truck for rent Pampanga", "group_name": "Trucking PH"},
        use_llm=True,
    )
    assert res_wing["qualified"] is False

    # Regression: LLM reason saying "NOT a wing van" must NEVER falsely reject a valid dump truck!
    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": true, "confidence": "high", "capacity_cbm": "18", "truck_type": "HOWO 10W Dump Truck", "reason": "Confirmed 10-wheeler 18 CBM standard dump truck, not wing van"}',
    )
    res_ok = dumptruck_llm.qualify_post(
        {"post_text": "10 wheeler HOWO dump truck for rent Pampanga (hindi wing type)", "group_name": "Dump Truck PH"},
        use_llm=True,
    )
    assert res_ok["qualified"] is True
    assert res_ok["capacity_cbm"] == "18"

    # Unstated CBM on a 10-wheeler HOWO standard dump truck rental should qualify so we can ask in DM
    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"qualified": true, "confidence": "medium", "capacity_cbm": "", "truck_type": "HOWO 10W Dump Truck", "reason": "10-wheeler standard dump truck for rent; verify >= 18 CBM in DM"}',
    )
    res_unstated = dumptruck_llm.qualify_post(
        {"post_text": "FOR RENT: HOWO 10 wheeler dump truck available Bulacan PM for rate", "group_name": "Dumptruck For Rent Philippines"},
        use_llm=True,
    )
    assert res_unstated["qualified"] is True
    assert res_unstated["capacity_cbm"] == ""


def test_inbox_negotiates_down_when_rate_above_15k(tmp_path: Path):
    import dumptruck_agent
    import dumptruck_state

    lead = {
        "Rank": "1",
        "Operator_Name": "Metro Hauling 10W",
        "Messenger_Thread_ID": "1000222333",
        "Truck_Capacity_CBM": "20",
        "Truck_Type": "HOWO 10W",
        "Location": "Bulacan",
        "Driver_Included": "Yes",
        "Fuel_Included": "No",
        "Unit_Count": "3",
        "Rate_PHP_Per_Month": "",
        "Rate_PHP_Per_Day": "",
        "Rate_PHP_Per_Trip": "",
        "Rate_PHP_Per_CBM": "",
        "Outreach_Status": "Contacted",
    }
    state = dumptruck_state.load_state(tmp_path / "state.json")

    # Operator quotes P18,000/day (> 15k target) even though all other fields are complete
    ev = dumptruck_agent.evaluate_inbox_thread(
        lead=lead,
        thread_id="1000222333",
        messages=[{"sender": "them", "text": "P18,000/day po ang 20cbm 10 wheeler dump truck namin."}],
        attachments=[],
        state=state,
        today="2026-12-14",
        use_llm=False,
    )
    assert ev["quote_updated"] is True
    assert lead["Rate_PHP_Per_Day"] == "18000"
    # Must politely negotiate toward 15,000 PHP target (once!)
    assert ev["should_reply"] is True
    assert "15,000" in ev["reply_text"] or "15k" in ev["reply_text"].lower()


def test_group_relevance_filter_removes_noise_and_wingvan_groups():
    import dumptruck_safety

    # Real high-value dump truck / heavy equipment groups MUST pass
    for good in (
        "Dumptruck For Rent Philippines",
        "DUMPTRUCK 10w & 12w HAULING AND RENTAL (COD, WEEKLY PAYMENT)",
        "Dump Truck Rental Philippines",
        "Heavy Equipment and Trucks Philippines - Buy, Sell and Rent",
        "HAULING PROJECT FOR DUMP TRUCKS 12W&10WHEELER LEGIT NO CUT, NO AGENTS",
    ):
        ok, _ = dumptruck_safety.is_relevant_dumptruck_group(good)
        assert ok is True, f"Expected relevant group: {good}"

    # Noise / personal / wing-van / lipat-bahay / mini-dump / driver-hiring / spare-parts MUST be rejected
    for bad in (
        "Naruto [FNT]",
        "BHNHS Senior High School",
        "URGENT JOB HIRING PHILIPPINES",
        "10 wheelers wingvan for mindanao trucking only",
        "LIPAT BAHAY, TRUCK FOR RENT and ETC. (PAMPANGA)",
        "China Trucks Spare Parts Philippines",
        "Trailer truck driver & helper hiring Philippines",
        "Minidump Truck FOR SALE!",
        "BOOM TRUCK FOR RENT",
    ):
        ok, _ = dumptruck_safety.is_relevant_dumptruck_group(bad)
        assert ok is False, f"Expected excluded group: {bad}"

