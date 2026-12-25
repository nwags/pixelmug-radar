"""Show the voice commands PMC will build for this app, and warn about unclear ones.

Needs no microphone, speech software or network. This checks labels for common conflicts before installation.
Whether the speech model knows every word can only be seen on the Mug page in PMC.
"""
from pathlib import Path
import re
import sys

RESERVED = ("stop listening", "hey mug")  # These always belong to the mug.
LEAVING = ("go back", "go home")  # Yours if you use them, but then leaving needs "Hey Mug" first.
IGNORED = ("demo", "template", "example", "app", "the", "and")


def spoken(text):
    """Plain lower-case words, with digits and symbols removed."""
    words = re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])'(?=[a-z])", "", text.lower()))
    return " ".join(words[:5])


def review(manifest):
    """Return (phrases, warnings) for one provider manifest."""
    phrases, warnings, owners = [], [], {}
    name = " ".join(w for w in spoken(manifest["display_name"]).split() if w not in IGNORED)
    if name:
        phrases.append("open " + name + " app")
    else:
        warnings.append("display_name has no word that can be said; it opens only by menu position.")
    for control in manifest.get("controls", []):
        for choice in control.get("options", [control]):
            for part in choice["label"].split("/"):
                label, phrase = part.strip(), spoken(part)
                if len(phrase) < 2:
                    warnings.append('"%s" cannot be said; use words.' % label)
                elif phrase in RESERVED:
                    warnings.append('"%s" belongs to the mug and will not reach this app.' % label)
                elif phrase in owners:
                    warnings.append('"%s" and "%s" become the same phrase; only the first works.' % (owners[phrase], label))
                else:
                    owners[phrase] = label
                    phrases.append(phrase)
                    if phrase in LEAVING:
                        warnings.append('"%s" will reach this app, so people must say "Hey Mug" first to leave it.' % label)
                    if len(phrase) < 4:
                        warnings.append('"%s" is very short and easy to mishear.' % label)
    for phrase in owners:
        longer = [other for other in (*owners, *RESERVED, *LEAVING) if other.startswith(phrase + " ")]
        if longer:
            warnings.append('"%s" also starts "%s"; both become slower.' % (phrase, longer[0]))
    return phrases, warnings


if __name__ == "__main__":
    project = Path(__file__).resolve().parent
    sys.path.insert(0, str(project))
    from verify_sdk import verify_sdk
    sys.path.insert(0, str(verify_sdk(project)))
    from provider import create_provider
    found, notes = review(create_provider().get_manifest())
    print("People can say:")
    for item in found:
        print("  " + item)
    for note in notes:
        print("CHECK: " + note)
    print("VOICE_REVIEW=" + ("CHECK" if notes else "CLEAR"))
