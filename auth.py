"""Password hashing for Prompt Manager logins (stdlib only).

Create a login:   python auth.py
Self-check:       python auth.py --test
"""
import getpass
import hashlib
import hmac
import secrets
import sys

ITERATIONS = 600_000  # OWASP 2023 recommendation for PBKDF2-SHA256
_DUMMY_SALT = "00" * 16


def hash_password(password, salt=None, iterations=ITERATIONS):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password, stored):
    """True only if password matches stored hash. Unknown users take the same time as known ones."""
    if not stored:
        hash_password(password, _DUMMY_SALT)  # same work as a real check, so timing doesn't reveal usernames
        return False
    try:
        algo, iterations, salt, _ = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        return hmac.compare_digest(hash_password(password, salt, int(iterations)), stored)
    except ValueError:
        return False


if __name__ == "__main__":
    if "--test" in sys.argv:
        h = hash_password("correct horse")
        assert verify_password("correct horse", h)
        assert not verify_password("wrong", h)
        assert not verify_password("correct horse", None)
        assert not verify_password("correct horse", "garbage")
        assert hash_password("a") != hash_password("a"), "salts must differ"
        print("OK: hashing and verification work")
        sys.exit()

    username = input("Username (lowercase, no spaces): ").strip().lower()
    name = input("Full name (shown in History): ").strip()
    email = input("Email (shown in GitHub commits): ").strip()
    pw = getpass.getpass("Password (min 10 characters): ")
    if len(pw) < 10:
        sys.exit("Password too short. Use at least 10 characters.")
    if pw != getpass.getpass("Repeat password: "):
        sys.exit("Passwords don't match.")
    print("\nAdd this to .streamlit/secrets.toml (or the Secrets page when deployed):\n")
    print(f'[users.{username}]\nname = "{name}"\nemail = "{email}"\npassword_hash = "{hash_password(pw)}"')
