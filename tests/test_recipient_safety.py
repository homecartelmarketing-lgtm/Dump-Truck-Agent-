"""Regression tests proving Messenger DMs can NEVER be sent into another person's open chat dock."""
from __future__ import annotations

import asyncio
from typing import Any

import dumptruck_agent


def test_recipient_header_matching_blocks_wrong_person() -> None:
    # Exact incident reproduction: open chat dock is Noel Batatan while target is Ando Dee P. Ramos!
    assert dumptruck_agent._recipient_header_matches("Noel Batatan | Active now", "Ando Dee P. Ramos") is False
    assert dumptruck_agent._recipient_header_matches("Andi To Sales Rental", "Ando Dee P. Ramos") is False
    assert dumptruck_agent._recipient_header_matches("", "Ando Dee P. Ramos") is False

    # Valid matches
    assert dumptruck_agent._recipient_header_matches("Ando Dee P. Ramos | Active now", "Ando Dee P. Ramos") is True
    assert dumptruck_agent._recipient_header_matches("Conversation with Ando Dee Ramos", "Ando Dee P. Ramos") is True
    assert dumptruck_agent._recipient_header_matches("Noel Batatan", "Noel Batatan") is True
    assert dumptruck_agent._recipient_header_matches("HEAVY Equipment/dump TRUCK Rental", 'HEAVY Equipment/dump TRUCK Rental"".') is True


def test_locate_messenger_composer_hard_blocks_leftover_noel_dock() -> None:
    class FakeCDP:
        def __init__(self, cands: list[dict[str, Any]]) -> None:
            self.cands = cands

        async def eval(self, js: str) -> Any:
            return self.cands

    # Only Noel Batatan's leftover chat dock is open -> MUST refuse for Ando Dee P. Ramos!
    cdp_wrong = FakeCDP([{"x": 900, "y": 650, "header": "Noel Batatan | Active now", "is_dialog": True}])
    res_bad = asyncio.run(dumptruck_agent._locate_messenger_composer(cdp_wrong, expected_recipient="Ando Dee P. Ramos"))
    assert res_bad["ok"] is False
    assert res_bad.get("mismatch") is True

    # Two docks open (Noel Batatan + Ando Dee P. Ramos) -> MUST pick ONLY Ando's exact coordinates!
    cdp_both = FakeCDP(
        [
            {"x": 900, "y": 650, "header": "Noel Batatan | Active now", "is_dialog": True},
            {"x": 550, "y": 650, "header": "Ando Dee P. Ramos", "is_dialog": True},
        ]
    )
    res_good = asyncio.run(dumptruck_agent._locate_messenger_composer(cdp_both, expected_recipient="Ando Dee P. Ramos"))
    assert res_good["ok"] is True
    assert res_good["x"] == 550
