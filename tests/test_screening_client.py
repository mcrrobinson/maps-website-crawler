import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maps_crawler.screening_client import _extract_output_text, _tile_full_page, parse_screening_response


def _fake_image_bytes(width, height) -> bytes:
    img = Image.new("RGB", (width, height), color=(10, 20, 30))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_yes_response_needs_review():
    assert parse_screening_response("yes") is True
    assert parse_screening_response("Yes") is True
    assert parse_screening_response("  YES\n") is True
    assert parse_screening_response("yes, the layout is broken") is True


def test_no_or_other_response_does_not_need_review():
    assert parse_screening_response("no") is False
    assert parse_screening_response("") is False
    assert parse_screening_response("The site looks fine.") is False


def test_extract_output_text_finds_message_content():
    payload = {
        "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "yes"}]},
        ]
    }
    assert _extract_output_text(payload) == "yes"


def test_extract_output_text_skips_non_message_items():
    # Reasoning models can emit a "reasoning" item before the actual message.
    payload = {
        "output": [
            {"type": "reasoning", "content": []},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "no"}]},
        ]
    }
    assert _extract_output_text(payload) == "no"


def test_extract_output_text_returns_empty_when_missing():
    assert _extract_output_text({"output": []}) == ""
    assert _extract_output_text({}) == ""


def test_tile_full_page_returns_single_tile_for_normal_aspect_image():
    tiles = _tile_full_page(_fake_image_bytes(400, 700), max_aspect_ratio=2.0)

    assert len(tiles) == 1
    img = Image.open(BytesIO(tiles[0]))
    assert img.size == (400, 700)


def test_tile_full_page_slices_tall_image_top_to_bottom():
    # 400 wide x 5000 tall, capped at 2x aspect -> 800px tall tiles -> 7 tiles
    tiles = _tile_full_page(_fake_image_bytes(400, 5000), max_aspect_ratio=2.0)

    assert len(tiles) == 7
    total_height = sum(Image.open(BytesIO(t)).size[1] for t in tiles)
    assert total_height == 5000
    for tile in tiles[:-1]:
        assert Image.open(BytesIO(tile)).size == (400, 800)


def test_tile_full_page_respects_max_tiles_cap():
    tiles = _tile_full_page(_fake_image_bytes(200, 100000), max_aspect_ratio=2.0, max_tiles=5)

    assert len(tiles) == 5
