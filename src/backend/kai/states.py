from enum import StrEnum


class Status(StrEnum):
    Queued = "Queued"
    Planning = "Planning"
    Running = "Running"
    Review = "Review"
    AwaitingApproval = "AwaitingApproval"
    Done = "Done"
    Failed = "Failed"


class IllegalTransition(Exception):
    pass


_S = Status
ALLOWED = {
    _S.Queued: {_S.Planning},
    _S.Planning: {_S.Running, _S.Failed},
    _S.Running: {_S.Review, _S.AwaitingApproval, _S.Failed},
    _S.Review: {_S.Running, _S.AwaitingApproval, _S.Done, _S.Failed},
    _S.AwaitingApproval: {_S.Running, _S.Failed},
    _S.Done: set(),
    _S.Failed: set(),
}
TERMINAL = {_S.Done, _S.Failed}


def can_transition(a, b) -> bool:
    return Status(b) in ALLOWED[Status(a)]
