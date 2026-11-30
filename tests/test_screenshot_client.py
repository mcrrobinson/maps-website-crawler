import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maps_crawler.screenshot_client import _looks_like_consent_accept


def test_matches_common_accept_phrasings():
    for text in [
        "Accept All",
        "  Accept All Cookies  ",
        "ALLOW ALL",
        "I Agree",
        "Agree to all",
        "Got it",
        "I understand",
        "Allow Cookies",
        "Accept additional cookies",  # BBC's actual wording — no "accept cookies"/"accept all" substring
    ]:
        assert _looks_like_consent_accept(text) is True, text


def test_does_not_match_unrelated_buttons():
    for text in ["Learn more", "Submit", "Close", "Sign up", "", "   "]:
        assert _looks_like_consent_accept(text) is False, text


def test_does_not_match_reject_or_manage_options():
    """Clicking these would narrow/reject consent rather than dismiss the
    banner with an accept action — must never match, even though these
    phrases also commonly appear right next to "Accept all" on the same
    banner."""
    for text in [
        "Reject All",
        "Decline",
        "Necessary only",
        "Manage preferences",
        "Cookie settings",
        "Customize",
    ]:
        assert _looks_like_consent_accept(text) is False, text
