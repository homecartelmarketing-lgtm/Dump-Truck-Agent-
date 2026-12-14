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
