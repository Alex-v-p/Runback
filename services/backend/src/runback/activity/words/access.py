"""Setup, signing in and the password. No password or code is ever part of an entry."""

from runback.activity.words.base import Line, Words, counted, words_for


def _device(line: Line) -> str | None:
    return line.event.device_label


def _on(line: Line) -> str:
    device = _device(line)

    return f" on {device}" if device else ""


def _signed_out(line: Line) -> str | None:
    devices = line.facts.get("signed_out")

    return None if devices is None else f"{counted(len(devices), 'device')} signed out."


def _refused(line: Line, what: str) -> Words:
    return Words(f"Wrong {what}", _device(line))


@words_for("auth.setup", kind="access")
def setup(line: Line) -> Words:
    if line.event.outcome == "failed":
        return _refused(line, "setup code")

    return Words("Runback was set up", f"On {device}." if (device := _device(line)) else None)


@words_for("auth.sign_in", kind="access")
def signed_in(line: Line) -> Words:
    if line.event.outcome == "failed":
        return _refused(line, "password")

    return Words(f"Signed in{_on(line)}")


@words_for("auth.sign_out", kind="access")
def signed_out(line: Line) -> Words:
    return Words(f"Signed out{_on(line)}")


@words_for("auth.session_ended", "auth.other_sessions_ended", kind="access")
def devices_signed_out(line: Line) -> Words | None:
    ended = [item.get("name") for item in line.facts.get("signed_out", [])]

    if not ended:
        return None

    if len(ended) > 1:
        return Words(f"{len(ended)} devices signed out")

    source = f" from {device}" if (device := _device(line)) else ""

    return Words(f"{ended[0] or 'A device'} signed out{source}")


@words_for("auth.password_changed", kind="access")
def password_changed(line: Line) -> Words:
    if line.event.outcome == "failed":
        return _refused(line, "current password")

    return Words("Password changed", _signed_out(line))


@words_for("auth.password_reset", kind="access")
def password_reset(line: Line) -> Words:
    if line.event.outcome == "failed":
        return _refused(line, "reset code")

    return Words("Password reset with a code from the server", _signed_out(line))


@words_for("auth.reset_code_created", kind="access")
def reset_code_made(line: Line) -> Words:
    return Words("Reset code made on the server", "It works once, for 15 minutes.")


@words_for("auth.attempts_blocked", kind="access")
def attempts_blocked(line: Line) -> Words:
    # The saved summary names what was tried.
    purpose = line.facts.get("purpose")

    if purpose in ("sign_in", "known_device"):
        return Words("Signing in paused", "After too many wrong passwords.")

    if purpose == "password_change":
        return Words("Changing the password paused", "After too many wrong passwords.")

    return Words("Signing in paused" if purpose is None else "Wrong codes, too many times")
