import ast
from pathlib import Path


EXPECTED_ANGEL_ANOMALIES = [
    "Angel Burrow",
    "Angel Hideaway",
    "Angel Hidden Hideaway",
    "Angel Forsaken Hideaway",
    "Angel Forlorn Hideaway",
    "Angel Refuge",
    "Angel Den",
    "Angel Hidden Den",
    "Angel Forsaken Den",
    "Angel Forlorn Den",
    "Angel Yard",
    "Angel Rally Point",
    "Angel Hidden Rally Point",
    "Angel Forsaken Rally Point",
    "Angel Forlorn Rally Point",
    "Angel Port",
    "Angel Hub",
    "Angel Hidden Hub",
    "Angel Forsaken Hub",
    "Angel Forlorn Hub",
    "Angel Haven",
    "Angel Sanctum",
]
# Level 9-10 sites of the other factions, from the EVE University wiki
EXPECTED_OTHER_L9_10 = {
    "Blood Haven": (9, None), "Blood Sanctum": (10, 1),
    "Guristas Haven": (9, None), "Guristas Sanctum": (10, 1),
    "Sansha Haven": (9, None), "Sansha Sanctum": (10, 1), "Sansha Forsaken Sanctum": (10, 3),
    "Serpentis Haven": (9, None), "Serpentis Sanctum": (10, 1), "Serpentis Forsaken Sanctum": (10, 3),
}


def _backend_anomalies():
    source = Path("app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "ANOMALIES"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("ANOMALIES assignment not found in app.py")


def test_angel_catalog_matches_backend_and_faction_selector():
    assert _backend_anomalies() == EXPECTED_ANGEL_ANOMALIES + list(EXPECTED_OTHER_L9_10)
    source = Path("static/site_selector.js").read_text(encoding="utf-8")
    for anomaly in EXPECTED_ANGEL_ANOMALIES:
        assert f'anomaly:"{anomaly}"' in source


    expected_ratings = {
        "Angel Hideaway": (1, 1),
        "Angel Hidden Hideaway": (1, 2),
        "Angel Forsaken Hideaway": (1, 3),
        "Angel Forlorn Hideaway": (1, 4),
        "Angel Burrow": (2, None),
        "Angel Refuge": (3, None),
        "Angel Den": (4, 1),
        "Angel Hidden Den": (4, 2),
        "Angel Forsaken Den": (4, 3),
        "Angel Forlorn Den": (4, 4),
        "Angel Yard": (5, None),
        "Angel Rally Point": (6, 1),
        "Angel Hidden Rally Point": (6, 2),
        "Angel Forsaken Rally Point": (6, 3),
        "Angel Forlorn Rally Point": (6, 4),
        "Angel Port": (7, None),
        "Angel Hub": (8, 1),
        "Angel Hidden Hub": (8, 2),
        "Angel Forsaken Hub": (8, 3),
        "Angel Forlorn Hub": (8, 4),
        "Angel Haven": (9, None),
        "Angel Sanctum": (10, 1),
    }
    for anomaly, (tier, level) in expected_ratings.items():
        level_src = "null" if level is None else str(level)
        assert f'anomaly:"{anomaly}",tier:{tier},level:{level_src}' in source

    expected_art = {
        "hideaway": "angel-hideaway.webp",
        "den": "angel-den.webp",
        "hub": "angel-hub.webp",
        "haven": "angel-haven.webp",
        "sanctum": "angel-sanctum.webp",
    }
    for family, filename in expected_art.items():
        assert f'{family}:"/static/site_art/{filename}?v=1"' in source
        asset = Path("static/site_art") / filename
        assert asset.exists() and asset.stat().st_size > 4_000
        payload = asset.read_bytes()
        assert payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"

    # Family routing must stay deterministic and the old generic Tracker artwork
    # must not be used by the Site Catalog preview anymore.
    assert 'if(/Sanctum$/.test(anomaly))return "sanctum"' in source
    assert 'if(/Haven$/.test(anomaly))return "haven"' in source
    assert 'if(anomaly.includes("Hideaway"))return "hideaway"' in source
    assert 'anomaly.includes("Den"))return "den"' in source
    assert "art_tracker.webp" not in source


def test_other_faction_level_9_10_sites_in_picker_and_shipped_data():
    source = Path("static/site_selector.js").read_text(encoding="utf-8")
    for anomaly, (tier, level) in EXPECTED_OTHER_L9_10.items():
        level_src = "null" if level is None else str(level)
        assert f'anomaly:"{anomaly}",tier:{tier},level:{level_src}' in source
    data = Path("static/site_data_l9_10.js").read_text(encoding="utf-8")
    for anomaly in EXPECTED_OTHER_L9_10:
        assert f'"{anomaly}":{{variants:' in data
    page = Path("templates/react.html").read_text(encoding="utf-8")
    assert "site_data_l9_10.js" in page and "npc_ewar_data_l9_10.js" in page
