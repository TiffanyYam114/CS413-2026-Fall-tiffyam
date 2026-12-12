"""OS locks are released even if the owning process is killed."""

import os
from pathlib import Path


class StorageError(RuntimeError):
    """Safe operator-facing error without account data or SQL diagnostics."""


def companion(path, suffix):
    return Path(str(path) + suffix)


class FileLease:
    def __init__(self, path):
        self.path = Path(path)
        self.file = None

    def acquire(self):
        if self.file is not None:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        handle = os.fdopen(fd, 'r+b', buffering=0)
        try:
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b'\0')
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise StorageError('Database is in use. Stop the application or other maintenance command and retry.') from None
        self.file = handle
        return self

    def close(self):
        if self.file is not None:
            handle, self.file = self.file, None
            try:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *args):
        self.close()


def service_lease(path):
    return FileLease(companion(path, '.service.lock'))


def maintenance_lease(path):
    return FileLease(companion(path, '.maintenance.lock'))
