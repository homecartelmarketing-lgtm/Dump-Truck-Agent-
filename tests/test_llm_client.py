from pathlib import Path


def test_load_templates_and_rotation():
    import dumptruck_llm

    tpls = dumptruck_llm.load_inquiry_templates()
    assert len(tpls["comment"]) >= 4
    assert len(tpls["dm"]) >= 4

    c0 = dumptruck_llm.pick_rotated_template("comment", 0)
    c1 = dumptruck_llm.pick_rotated_template("comment", 1)
    assert c0 != c1
    assert "18" in c0

    d0 = dumptruck_llm.pick_rotated_template("dm", 0)
    d1 = dumptruck_llm.pick_rotated_template("dm", 1)
    assert d0 != d1


def test_extract_quote_regex_php_variants_and_inclusions():
    import dumptruck_llm

    q1 = dumptruck_llm.extract_quote_regex(
        "Hi sir, 180k/month po for our 18cbm HOWO 10 wheeler. Bare unit / dry lease lang, no driver no diesel. "
        "We have 6 units available in Pampanga. Contact 0917-555-1234."
    )
    assert q1["Rate_PHP_Per_Month"] == "180000"
    assert q1["Truck_Capacity_CBM"] == "18"
    assert q1["Driver_Included"] == "No"
    assert q1["Fuel_Included"] == "No"
    assert q1["Unit_Count"] == "6"
    assert "09175551234" in q1["Phone_Number"].replace("-", "")

    q2 = dumptruck_llm.extract_quote_regex(
        "Rate po namin is P8,500/day or ₱3,200 per trip, 250/cbm. With driver and diesel included (wet lease). "
        "4 units Shacman 12W ready to deploy in Bulacan."
    )
    assert q2["Rate_PHP_Per_Day"] == "8500"
    assert q2["Rate_PHP_Per_Trip"] == "3200"
    assert q2["Rate_PHP_Per_CBM"] == "250"
    assert q2["Driver_Included"] == "Yes"
    assert q2["Fuel_Included"] == "Yes"
    assert q2["Unit_Count"] == "4"

    # Must NEVER confuse "18 cbm" with PHP rate!
    q3 = dumptruck_llm.extract_quote_regex("Available 18bm dump truck in Cavite, PM for price.")
    assert q3["Rate_PHP_Per_Day"] == ""
    assert q3["Rate_PHP_Per_Month"] == ""
    assert q3["Rate_PHP_Per_Trip"] == ""
    assert q3["Rate_PHP_Per_CBM"] == ""
    assert q3["Truck_Capacity_CBM"] == "18"


def test_load_qwen_credentials_from_env_file(tmp_path: Path, monkeypatch):
    import dumptruck_llm

    monkeypatch.delenv("ALIBABA_TOKEN_PLAN_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        'ALIBABA_TOKEN_PLAN_API_KEY="sk-test-123"\nALIBABA_TOKEN_PLAN_BASE_URL=https://dashscope-intl.aliyuncs.com/compatible-mode/v1/\n',
        encoding="utf-8",
    )
    key, url = dumptruck_llm.load_qwen_credentials(env_path=env_file)
    assert key == "sk-test-123"
    assert url == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"


def test_qualify_post_offline_and_mocked_llm(monkeypatch):
    import dumptruck_llm

    # Offline deterministic fallback when use_llm=False
    res_off = dumptruck_llm.qualify_post(
        {
            "post_text": "FOR RENT: 3 units 18bm HOWO 10W dump truck in Cavite, 175k/month bare unit.",
            "group_name": "Dump Truck For Rent PH",
            "author_name": "Juan Hauling",
        },
        use_llm=False,
    )
    assert res_off["qualified"] is True
    assert res_off["capacity_cbm"] == "18"

    # Mocked LLM JSON response
    def fake_call(prompt, **kwargs):
        return '{"qualified": true, "confidence": "high", "capacity_cbm": "18", "truck_type": "HOWO 10W", "unit_count": "5", "location": "Pampanga", "reason": "Confirmed 18 CBM rental fleet"}'

    monkeypatch.setattr(dumptruck_llm, "call_llm_text", fake_call)
    res_llm = dumptruck_llm.qualify_post(
        {"post_text": "HOWO 10 wheeler dump trucks for rent Pampanga", "group_name": "Heavy Equipment PH"},
        use_llm=True,
    )
    assert res_llm["qualified"] is True
    assert res_llm["truck_type"] == "HOWO 10W"
    assert res_llm["unit_count"] == "5"


def test_draft_messenger_reply_validates_and_falls_back_on_unsafe_output(monkeypatch):
    import dumptruck_llm

    # Unsafe LLM reply containing external link must trigger safe fallback
    monkeypatch.setattr(
        dumptruck_llm,
        "call_llm_text",
        lambda *a, **kw: '{"reply": "Visit https://evil-phish.example/deal now!", "needs_human": false}',
    )
    out = dumptruck_llm.draft_messenger_reply(
        lead_row={"Operator_Name": "Kuya Ben Trucking", "Location": "Bulacan"},
        messages=[{"sender": "them", "text": "180k/month po"}],
        missing_fields=["Driver_Included", "Fuel_Included", "Unit_Count"],
        use_llm=True,
    )
    assert out["reply"]
    assert "evil-phish" not in out["reply"]
    assert "driver" in out["reply"].lower() or "diesel" in out["reply"].lower()


def test_draft_initial_outreach_rotates_and_validates():
    import dumptruck_llm

    out0 = dumptruck_llm.draft_initial_outreach(
        {"Operator_Name": "ABC Hauling", "Group_Name": "Dump Truck PH", "Location": "Cavite"},
        mode="both",
        variant_index=0,
        use_llm=False,
    )
    out1 = dumptruck_llm.draft_initial_outreach(
        {"Operator_Name": "XYZ Trucking", "Group_Name": "Dump Truck PH", "Location": "Bulacan"},
        mode="both",
        variant_index=1,
        use_llm=False,
    )
    assert out0["comment"] != out1["comment"]
    assert out0["dm"] != out1["dm"]
    assert "18" in out0["comment"]
    assert "18" in out0["dm"]


def test_obsidian_qwen_instructions_and_anti_repetition_retry(tmp_path: Path, monkeypatch):
    import dumptruck_llm
    import dumptruck_state

    # 1. Live Obsidian note loading strips frontmatter and reflects user edits immediately
    note = tmp_path / "Qwen Outreach Instructions.md"
    note.write_text(
        "---\ntitle: Test\n---\n\nCUSTOM_OBSIDIAN_RULE: Always sound natural and never repeat.\n",
        encoding="utf-8",
    )
    loaded = dumptruck_llm.load_qwen_outreach_instructions(note)
    assert "CUSTOM_OBSIDIAN_RULE" in loaded
    assert not loaded.startswith("---")

    # 2. Similarity guard forces automatic retry when Qwen repeats a recent DM/comment
    prev_comment = "Boss Juan, available pa po ba yung HOWO 10W niyo sa Bulacan? Nag-PM po ako."
    prev_dm = "Hi Juan po! Ask lang kung available pa yung 10W dump truck niyo sa Bulacan at magkano best rate?"

    calls: list[dict] = []

    def fake_llm(prompt: str, **kwargs):
        calls.append({"prompt": prompt, "system": kwargs.get("system", ""), "temperature": kwargs.get("temperature")})
        # Comment attempt 1 -> near-duplicate of prev_comment (must trigger retry!)
        if "Facebook Group COMMENT" in prompt and "CRITICAL RETRY" not in prompt:
            return "Boss Juan, available pa po ba yung HOWO 10W niyo sa Bulacan? Nag-PM po ako!"
        if "Facebook Group COMMENT" in prompt and "CRITICAL RETRY" in prompt:
            return "Good day sir, open pa po ba yung 20 CBM dump truck rental niyo? Pa-check po inbox salamat."
        # DM attempt 1 -> near-duplicate of prev_dm (must trigger retry!)
        if "Messenger DM" in prompt and "CRITICAL RETRY" not in prompt:
            return "Hi Juan po! Ask lang kung available pa yung 10W dump truck niyo sa Bulacan at magkano best rate po?"
        return "Kamusta sir? Naghahanap kami ng 20 CBM dump body (hindi wing type), pasok kaya sa 15k pababa ang renta?"

    monkeypatch.setattr(dumptruck_llm, "call_llm_text", fake_llm)
    out = dumptruck_llm.draft_initial_outreach(
        {"Operator_Name": "Juan Dela Cruz", "Truck_Type": "HOWO 10W", "Truck_Capacity_CBM": "20", "Location": "Bulacan"},
        mode="both",
        variant_index=0,
        use_llm=True,
        instructions_path=note,
        recent_comments=[prev_comment],
        recent_dms=[prev_dm],
    )
    # Must have retried BOTH comment and DM -> 4 LLM calls total, all carrying live Obsidian system instructions
    assert len(calls) == 4
    assert all("CUSTOM_OBSIDIAN_RULE" in c["system"] for c in calls)
    assert calls[0]["temperature"] >= 0.8
    assert calls[1]["temperature"] > calls[0]["temperature"]
    assert "Good day sir" in out["comment"]
    assert "Kamusta sir" in out["dm"]

    # 3. Offline fallback generates 10 distinct comments & DMs without repeating
    seen_c: list[str] = []
    seen_d: list[str] = []
    for i in range(10):
        res = dumptruck_llm.draft_initial_outreach(
            {"Operator_Name": f"Operator {i}", "Truck_Type": "10W Dump Truck", "Truck_Capacity_CBM": "20", "Location": "Cavite"},
            mode="both",
            variant_index=i,
            use_llm=False,
            recent_comments=seen_c,
            recent_dms=seen_d,
        )
        assert res["comment"] not in seen_c
        assert res["dm"] not in seen_d
        seen_c.append(res["comment"])
        seen_d.append(res["dm"])

    # 4. State remembers last 30 sent items cleanly
    st = dumptruck_state._default_state()
    for i in range(35):
        dumptruck_state.record_recent_outreach(st, "dm", f"unique dm {i}", max_items=30)
    assert len(st["recent_dms"]) == 30
    assert st["recent_dms"][0] == "unique dm 5"

