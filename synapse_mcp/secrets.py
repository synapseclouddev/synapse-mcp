import re
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import PurePath, PurePosixPath

NAMES = (
    ".env", ".env.*", "*.env", ".envrc",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk", "*.asc", "*.gpg",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    ".npmrc", ".pypirc", ".netrc", "_netrc", ".pgpass", ".htpasswd", ".git-credentials", ".dockercfg",
    "credentials", "credentials.json", "credentials.*.json", "client_secret*.json",
    "service-account*.json", "service_account*.json", "secrets.y*ml", "secrets.json", "secrets.toml",
    "*.tfstate", "*.tfstate.*", "*.tfvars", "*.tfvars.json",
)  # fmt: skip
SAMPLES = ("*.example", "*.sample", "*.template", "*.dist", "*.pub")
FOLDERS = {".aws", ".ssh", ".gnupg", ".kube", ".docker", ".azure", ".gcloud"}
NESTED = {(".config", "gcloud")}

CONTENT = {
    "a private key": rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----(?:\\r|\\n|\s)+[A-Za-z0-9+/=:, -]{24}",
    "an AWS key": rb"\b(?:AKIA|ASIA)(?![A-Z0-9]{9}EXAMPLE)[A-Z0-9]{16}\b",
    "a GitHub token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60})",
    "a GitLab token": rb"\bglpat-[A-Za-z0-9_-]{20}",
    "a Slack token": rb"\bxox[abprs]-[0-9]{8}[A-Za-z0-9-]{12}",
    "a Stripe key": rb"\b[rs]k_live_[A-Za-z0-9]{20}",
    "a Google key": rb"\bAIza[A-Za-z0-9_-]{35}",
    "an API key": rb"\bsk-(?:ant|proj)-[A-Za-z0-9_-]{32}",
    "an npm token": rb"\bnpm_[A-Za-z0-9]{36}",
    "a PyPI token": rb"\bpypi-AgEI[A-Za-z0-9_-]{32}",
    "a Synapse token": rb"\bsyn_(?:admin|join|session(?:_app)?|key)_[0-9a-f]{64}",
}
PUBLIC_BLOCKS = {b"CERTIFICATE", b"TRUSTED CERTIFICATE", b"X509 CRL", b"PUBLIC KEY", b"RSA PUBLIC KEY"}
BLOCK = re.compile(rb"-----BEGIN ([^\r\n]*?)-----")
SCANS = {what: re.compile(pattern) for what, pattern in CONTENT.items()}


def secret_name(path: str) -> bool:
    """Whether files with this path usually hold secrets."""
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]

    if _credential_folders(parts[:-1]) or nested_folder(PurePosixPath(path)):
        return True

    if any(fnmatchcase(name, sample) for sample in SAMPLES):
        return False

    return any(fnmatchcase(name, pattern) for pattern in NAMES)


def certificate_name(path: str) -> bool:
    """Whether only the ending `.pem`, which certificates and private keys share, makes the name a secret."""
    stem = path.lower().removesuffix(".pem")

    return stem != path.lower() and secret_name(path) and not secret_name(f"{stem}.crt")


def only_certificates(content: bytes) -> bool:
    """Whether every block of a PEM file is public."""
    blocks = set(BLOCK.findall(content))

    return bool(blocks) and blocks <= PUBLIC_BLOCKS and b"PRIVATE KEY" not in content.upper()


def secret_folder(path: PurePath) -> bool:
    """Whether this folder is, or is inside, one that holds credentials."""
    return _credential_folders(path.parts) or nested_folder(path)


def nested_folder(path: PurePath) -> bool:
    """Whether the path goes through a folder of credentials that is known by its parent too."""
    parts = [part.lower() for part in path.parts]

    return any(pair in NESTED for pair in zip(parts, parts[1:], strict=False))


def _credential_folders(parts: Sequence[str]) -> bool:
    return any(part.lower() in FOLDERS for part in parts)


def secret_content(content: bytes) -> str | None:
    """What kind of secret the content has, if any."""
    return next((what for what, scan in SCANS.items() if scan.search(content)), None)
