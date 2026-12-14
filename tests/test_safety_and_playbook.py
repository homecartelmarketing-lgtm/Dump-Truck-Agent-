from pathlib import Path


def test_facebook_url_allowlist_and_normalization():
    import dumptruck_safety

    assert dumptruck_safety.is_allowed_facebook_url("https://www.facebook.com/groups/dumptruckph/posts/12345/") is True
    assert dumptruck_safety.is_allowed_facebook_url("https://m.facebook.com/groups/987654321") is True
    assert dumptruck_safety.is_allowed_facebook_url("https://web.facebook.com/messages/t/100012345678901") is True
    # Direct messenger.com is disallowed (must stay on facebook.com/messages/t/)
    assert dumptruck_safety.is_allowed_facebook_url("https://www.messenger.com/t/12345") is False
    assert dumptruck_safety.is_allowed_facebook_url("https://wa.me/639171234567") is False
    assert dumptruck_safety.is_allowed_facebook_url("http://www.facebook.com/groups/123") is False

    gid, canonical = dumptruck_safety.normalize_fb_group_url(
        "https://m.facebook.com/groups/dumptruckrental.ph/?ref=share&mibextid=abc"
    )
    assert gid == "dumptruckrental.ph"
    assert canonical == "https://www.facebook.com/groups/dumptruckrental.ph/"

    post_norm = dumptruck_safety.normalize_fb_post_url(
        "https://web.facebook.com/groups/123456/permalink/789012345/?comment_id=99&__cft__=xyz"
    )
    assert post_norm == "https://www.facebook.com/groups/123456/permalink/789012345"

    assert dumptruck_safety.extract_messenger_thread_id("https://www.facebook.com/messages/t/10009988776655/") == "10009988776655"
    assert dumptruck_safety.extract_messenger_thread_id("https://www.facebook.com/messages/e2ee/t/7654321098765/") == "7654321098765"
    assert dumptruck_safety.extract_messenger_thread_id("https://www.facebook.com/groups/12345") == ""


def test_checkpoint_and_login_detection():
    import dumptruck_safety

    assert dumptruck_safety.is_facebook_checkpoint_url("https://www.facebook.com/checkpoint/1501092823525282/") is True
    assert dumptruck_safety.is_facebook_checkpoint_url(
        "https://www.facebook.com/groups/123",
        page_text="You're temporarily blocked from using this feature.",
    ) is True
    assert dumptruck_safety.is_facebook_checkpoint_url("https://www.facebook.com/groups/123", page_text="18 CBM HOWO for rent") is False

    assert dumptruck_safety.is_facebook_login_url("https://www.facebook.com/login/?next=...") is True
    assert dumptruck_safety.is_facebook_login_url(
        "https://www.facebook.com/",
        page_text="Log in to Facebook\nEmail address or phone number\nPassword",
    ) is True


def test_heuristic_screen_post_18cbm_for_rent():
    import dumptruck_safety

    # Strong accepts: 18 CBM / 18bm / 18 cubic dump truck FOR RENT
    ok, _ = dumptruck_safety.heuristic_screen_post(
        "FOR RENT: 5 units HOWO 10 wheeler 18cbm dump truck available for hauling Pampanga / Bulacan. Monthly or daily rate."
    )
    assert ok is True

    ok_bm, _ = dumptruck_safety.heuristic_screen_post(
        "Available 18bm dump truck pa-rent po, Shacman 12 wheeler, with driver. PM for rates!"
    )
    assert ok_bm is True

    # Clear rejects: "Looking For / LF" (other renters, NOT offering units)
    ok_lf, reason_lf = dumptruck_safety.heuristic_screen_post(
        "LF: 18 cbm dump truck for rent, need 10 units in Cavite ASAP!"
    )
    assert ok_lf is False
    assert "looking for" in reason_lf.lower()

    # Clear rejects: FOR SALE ONLY (no rental cue)
    ok_sale, reason_sale = dumptruck_safety.heuristic_screen_post(
        "FOR SALE: Brand new HOWO 18cbm dump truck 2026 model, cash or financing available."
    )
    assert ok_sale is False
    assert "sale" in reason_sale.lower()

    # Clear rejects: tiny 6cbm elf only (no 18 cbm mention)
    ok_small, reason_small = dumptruck_safety.heuristic_screen_post(
        "FOR RENT: Isuzu Elf 6 wheeler 6cbm mini dump truck for lipat bahay and hauling."
    )
    assert ok_small is False
    assert "capacity" in reason_small.lower() or "small" in reason_small.lower()

    # Clear rejects: driver job hiring / parts
    ok_parts, _ = dumptruck_safety.heuristic_screen_post(
        "Urgent hiring: 10 wheeler dump truck driver, stay-in, with restriction 3/CE license."
    )
    assert ok_parts is False

    # Ambiguous: mentions dump truck for rent without stating CBM -> None (send to LLM)
    ok_amb, _ = dumptruck_safety.heuristic_screen_post(
        "HOWO 10 wheeler dump trucks available for rent! Ready for deployment Luzon area, PM us."
    )
    assert ok_amb is None


def test_outbound_comment_and_reply_validation():
    import dumptruck_safety

    ok, err = dumptruck_safety.validate_outbound_comment(
        "Hi po, interested sa 18 CBM dump truck for rent. Pwede po malaman monthly/daily rate at kung kasama driver at diesel?"
    )
    assert ok is True, err

    # Rejects code blocks, external spam links, off-platform redirects, or excessive length
    bad1, _ = dumptruck_safety.validate_outbound_reply("Check my site https://spam-broker.xyz/promo")
    assert bad1 is False

    bad2, _ = dumptruck_safety.validate_outbound_reply("Message me on WhatsApp wa.me/639171234567")
    assert bad2 is False

    bad3, _ = dumptruck_safety.validate_outbound_reply("```json\n{\"reply\": \"hi\"}\n```")
    assert bad3 is False

    bad4, _ = dumptruck_safety.validate_outbound_comment("a" * 500)
    assert bad4 is False


def test_ack_bot_media_and_playbook(tmp_path: Path):
    import dumptruck_safety

    assert dumptruck_safety.is_ack_only("Ok po noted") is True
    assert dumptruck_safety.is_ack_only("180k/month po with driver") is False
    assert dumptruck_safety.is_ack_only("Saan po ang site?") is False

    assert dumptruck_safety.is_ai_bot_message("Thanks for messaging us. We try to be as responsive as possible.") is True
    assert dumptruck_safety.has_media_attachment([{"type": "pdf", "name": "rate_card.pdf"}]) is True
    assert dumptruck_safety.has_media_attachment([], text="Sent you the rate card pdf file po") is True
    assert dumptruck_safety.has_media_attachment([], text="180k monthly bare unit") is False

    pb = tmp_path / "learned_playbook.md"
    dumptruck_safety.append_pending_proposal(
        "Clarify 18 CBM actual box capacity",
        ["Always confirm if the 18 CBM rating is water-level or heaped capacity."],
        "Observed 2 operators quoting 16 CBM trucks as 18 CBM.",
        playbook_path=pb,
    )
    assert "### Pending Human Review" in pb.read_text(encoding="utf-8")
    assert dumptruck_safety.load_approved_rules(pb) == []

    # Simulate user approving a rule
    pb.write_text(
        "# Playbook\n\n### Approved Rules\n- Ask if driver and diesel are included.\n\n### Pending Human Review\n",
        encoding="utf-8",
    )
    assert dumptruck_safety.load_approved_rules(pb) == ["Ask if driver and diesel are included."]


def test_pause_file_and_cooldown_gate(tmp_path: Path):
    import dumptruck_safety
    import dumptruck_state

    assert dumptruck_safety.is_automation_paused(tmp_path, {})[0] is False
    pause = tmp_path / "data" / "PAUSE_AUTOMATION"
    pause.parent.mkdir(parents=True, exist_ok=True)
    pause.write_text("paused", encoding="utf-8")
    paused, why = dumptruck_safety.is_automation_paused(tmp_path, {})
    assert paused is True
    assert "PAUSE_AUTOMATION" in why

    pause.unlink()
    st = dumptruck_state.load_state(tmp_path / "state.json")
    dumptruck_state.set_cooldown(st, minutes=30, reason="facebook_login_required")
    paused2, why2 = dumptruck_safety.is_automation_paused(tmp_path, st)
    assert paused2 is True
    assert "facebook_login_required" in why2
