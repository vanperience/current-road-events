"""Durable provider access holds only. Never contains traffic or user records."""
import os
import stat

from .core import DataError, _FEED_ID, state_root


def _name(source_id):
    if not isinstance(source_id, str) or not _FEED_ID.fullmatch(source_id):
        raise DataError('invalid access-hold source')
    # Keep the operator's v5 names so an upgrade or rollback cannot lift a hold.
    return source_id + '.hold'


def held(root, source_id):
    path = state_root(root) / _name(source_id)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size != 0:
            raise DataError('unsafe durable access hold')
    return True


def hold(root, source_id):
    root = state_root(root)
    if held(root, source_id):
        return
    try:
        fd = os.open(root / _name(source_id), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        if not held(root, source_id):
            raise DataError('access hold not committed')
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
