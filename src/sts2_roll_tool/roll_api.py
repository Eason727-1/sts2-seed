from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests


BASE_URL = "https://sts.gg"


@dataclass(slots=True)
class AnalyzerClient:
    session: requests.Session
    timeout: int = 30

    @classmethod
    def create(cls) -> "AnalyzerClient":
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": "sts2-roll-tool/0.1.0",
                "Accept": "application/json, text/plain, */*",
            }
        )
        return cls(session=session)

    def fetch_map(
        self,
        *,
        seed: str,
        act: int,
        character: str,
        ascension: int,
        unlocked_epochs: list[str] | None = None,
        encounters_seen: list[str] | None = None,
        underdocks_discovered: bool | None = None,
        prior_unknowns_visited: list[int] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "seed": seed,
            "act": act,
            "ascension": ascension,
            "act1": "auto",
            "character": character.lower(),
        }
        if unlocked_epochs:
            payload["unlockedEpochs"] = unlocked_epochs
        if encounters_seen:
            payload["encountersSeen"] = encounters_seen
        if underdocks_discovered is not None:
            payload["underdocksDiscovered"] = underdocks_discovered
        if prior_unknowns_visited:
            payload["priorUnknownsVisited"] = prior_unknowns_visited
        return self._post_json("/api/sts2/map", payload)

    def fetch_rewards(
        self,
        *,
        seed: str,
        character: str,
        ascension: int,
        act_index: int,
        sequence: list[dict[str, Any]],
        unlocked_epochs: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "seed": seed,
            "character": character.lower(),
            "sequence": sequence,
            "actIndex": act_index,
            "ascension": ascension,
        }
        if unlocked_epochs:
            payload["unlockedEpochs"] = unlocked_epochs
        return self._post_json("/api/sts2/rewards", payload)

    def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = self.session.post(f"{BASE_URL}{path}", json=payload, timeout=self.timeout)
        response.raise_for_status()
        return response.json()
