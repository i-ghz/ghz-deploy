"""The two errors the engine raises on purpose. Anything else is a bug."""


class UserError(Exception):
    """Something the person can fix. The command prints the message and stops."""


class StepFailed(Exception):
    """A step of a deployment did not work. The message is the reason shown to the person."""
