"""Private stdin/stdout protocol for the integrated symmetric GPG vault editor."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


class VaultError(Exception):
    """Fixed diagnostic that never contains decrypted data."""


def parse_document(raw):
    """Accept JSON objects without duplicate keys or nonfinite numbers."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise VaultError("Duplicate JSON key")
            result[key] = value
        return result

    def invalid(_value):
        raise VaultError("Invalid JSON number")

    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
        json.dumps(value, allow_nan=False)
    except (ValueError, UnicodeError, RecursionError):
        raise VaultError("Invalid vault JSON") from None
    if not isinstance(value, dict):
        raise VaultError("Vault must be a JSON object")
    return value


def ciphertext(root):
    """Read existing encrypted data only; refuse plaintext and unsafe paths."""
    path = root / "secrets.json.gpg"
    plain = root / "secrets.json"
    if plain.exists() or plain.is_symlink() or path.is_symlink():
        raise VaultError("Resolve plaintext or symlinked vault files first")
    if not path.is_file():
        raise VaultError("Encrypted vault not found")
    return path.read_bytes()


def crypt(data, password, encrypt=False):
    """Use a private pipe for the password and another for document bytes."""
    if not isinstance(password, str) or not password or any(c in password for c in "\r\n\0"):
        raise VaultError("Enter a nonempty single-line passphrase")
    encoded = password.encode("utf-8")
    if len(encoded) > 1024:
        raise VaultError("Passphrase too long")
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, encoded + b"\n")
        os.close(write_fd)
        write_fd = None
        command = ["gpg", "--no-options", "--batch", "--quiet", "--no-tty",
                   "--pinentry-mode", "loopback", "--no-symkey-cache",
                   "--passphrase-fd", str(read_fd), "--output", "-"]
        command += ["--symmetric", "--armor", "--cipher-algo", "AES256"] if encrypt else ["--decrypt"]
        result = subprocess.run(command, input=data, capture_output=True,
                                pass_fds=(read_fd,), timeout=90, check=False)
        if result.returncode or not result.stdout:
            raise VaultError("GPG encryption or decryption failed")
        return result.stdout
    except (OSError, subprocess.TimeoutExpired):
        raise VaultError("GPG unavailable or timed out") from None
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def revision(data):
    """Identify the exact encrypted bytes without exposing their contents."""
    return hashlib.sha256(data).hexdigest()


def unlock(root, password):
    """Return a validated document over the private application pipe."""
    data = ciphertext(root)
    document = parse_document(crypt(data, password))
    return {"document": document, "revision": revision(data)}


def save(root, password, expected, document):
    """Serialize cooperating writers using the project directory inode."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VaultError("Another vault writer is active; retry after it closes") from None
        try:
            return save_locked(root, password, expected, document)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def save_locked(root, password, expected, document):
    """Verify password and revision, then publish only verified ciphertext."""
    old = ciphertext(root)
    if revision(old) != expected:
        raise VaultError("Vault changed externally; unlock again")
    original = parse_document(crypt(old, password))
    desired = parse_document(document)
    if json.dumps(original, sort_keys=True) == json.dumps(desired, sort_keys=True):
        return {"changed": False, "revision": expected}
    raw = json.dumps(desired, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    encrypted = crypt(raw, password, encrypt=True)
    if crypt(encrypted, password) != raw:
        raise VaultError("Encrypted vault verification failed")
    fd, temporary = tempfile.mkstemp(prefix=".vault-", dir=root)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        if ciphertext(root) != old:
            raise VaultError("Vault changed externally; unlock again")
        os.replace(temporary, root / "secrets.json.gpg")
    finally:
        Path(temporary).unlink(missing_ok=True)
    return {"changed": True, "revision": revision(encrypted)}


def main():
    """Only explicit private protocol calls decrypt; never echo exceptions."""
    try:
        root = Path(sys.argv[1]).resolve(strict=True)
        request = json.load(sys.stdin)
        if request["action"] == "unlock":
            result = unlock(root, request["password"])
        elif request["action"] == "save":
            result = save(root, request["password"], request["revision"], request["document"])
        else:
            raise VaultError("Unsupported vault action")
        print(json.dumps(result, allow_nan=False))
    except VaultError as error:
        print(json.dumps({"error": str(error)}))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        print(json.dumps({"error": "Vault request failed"}))


if __name__ == "__main__":
    main()
