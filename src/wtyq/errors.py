class RemoteError(Exception):
    pass


class ProtocolError(RemoteError):
    pass


class HostClosedError(RemoteError):
    pass


class OutcomeUnknownError(RemoteError):
    pass
