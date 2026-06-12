#!/usr/bin/env python3
"""
Communicate with Terraform Enterprise / HCP Terraform via the v2 API.

Performs three actions:
  1. Create an organization
  2. Create a workspace (configured for API/CLI-driven runs, i.e. no VCS repo)
  3. Create a run by uploading a configuration version (the "API-driven run"
     workflow, which is the programmatic equivalent of a CLI-driven run)

Auth: use a USER token (or an owners-team token). Organization tokens CANNOT
create configuration versions or runs, so they will fail at step 3.

Env vars:
  TFE_TOKEN     (required)  API token
  TFE_HOSTNAME  (optional)  e.g. tfe.mycompany.com  -- defaults to app.terraform.io
  TFE_ORG_EMAIL (optional)  admin email for the new org -- defaults below

Usage:
  export TFE_TOKEN="xxxx"
  export TFE_HOSTNAME="terraform.example.com"
  python3 tfe_api.py
"""

import io
import os
import sys
import tarfile
import time

import requests

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
HOSTNAME = os.environ.get("TFE_HOSTNAME", "app.terraform.io")
TOKEN = os.environ.get("TFE_TOKEN")
ORG_EMAIL = os.environ.get("TFE_ORG_EMAIL", "admin@example.com")

BASE_URL = f"https://{HOSTNAME}/api/v2"
MEDIA_TYPE = "application/vnd.api+json"

# TLS verification for self-hosted TFE with a self-signed / internal-CA cert.
#   TFE_CA_BUNDLE=/path/to/ca.pem  -> verify against your CA (recommended)
#   TFE_SKIP_VERIFY=1              -> disable verification (sandbox only)
# Default is normal verification against the system trust store.
_CA_BUNDLE = os.environ.get("TFE_CA_BUNDLE")
_SKIP_VERIFY = os.environ.get("TFE_SKIP_VERIFY", "").lower() in ("1", "true", "yes")
VERIFY = False if _SKIP_VERIFY else (_CA_BUNDLE or True)

# Single session so every call shares the same TLS verification setting.
SESSION = requests.Session()
SESSION.verify = VERIFY

if VERIFY is False:
    # Silence the noisy InsecureRequestWarning when verification is off.
    import urllib3

    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# What we'll create -- change these to taste.
ORG_NAME = "my-api-org"
WORKSPACE_NAME = "my-api-workspace"

# Minimal Terraform config to run (null + random only -- no cloud creds needed).
TF_CONFIG = {
    "main.tf": """
terraform {
  required_providers {
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

resource "random_pet" "this" {
  length = 2
}

output "pet_name" {
  value = random_pet.this.id
}
""".lstrip()
}


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #
def _headers():
    return {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": MEDIA_TYPE,
    }


def _request(method, path, **kwargs):
    """Wrapper that raises with the API error body on failure."""
    url = path if path.startswith("http") else f"{BASE_URL}{path}"
    resp = SESSION.request(method, url, headers=_headers(), **kwargs)
    if not resp.ok:
        raise RuntimeError(
            f"{method} {url} -> {resp.status_code}\n{resp.text}"
        )
    return resp


# --------------------------------------------------------------------------- #
# 1. Organization
# --------------------------------------------------------------------------- #
def create_organization(name, email):
    """Create an org. Returns the org name. Idempotent: skips if it exists."""
    payload = {
        "data": {
            "type": "organizations",
            "attributes": {"name": name, "email": email},
        }
    }
    resp = SESSION.post(
        f"{BASE_URL}/organizations", headers=_headers(), json=payload
    )
    if resp.status_code == 422 and "has already been taken" in resp.text:
        print(f"[org]       '{name}' already exists -- reusing")
        return name
    if not resp.ok:
        raise RuntimeError(f"create org -> {resp.status_code}\n{resp.text}")
    print(f"[org]       created '{name}'")
    return resp.json()["data"]["attributes"]["name"]


# --------------------------------------------------------------------------- #
# 2. Workspace
# --------------------------------------------------------------------------- #
def create_workspace(org, name):
    """Create a workspace for API/CLI-driven runs. Returns the workspace ID."""
    payload = {
        "data": {
            "type": "workspaces",
            "attributes": {
                "name": name,
                # remote execution; no VCS repo => API/CLI-driven workflow
                "auto-apply": False,
            },
        }
    }
    resp = SESSION.post(
        f"{BASE_URL}/organizations/{org}/workspaces",
        headers=_headers(),
        json=payload,
    )
    if resp.status_code == 422 and "has already been taken" in resp.text:
        # Look up the existing workspace ID
        ws = _request("GET", f"/organizations/{org}/workspaces/{name}")
        ws_id = ws.json()["data"]["id"]
        print(f"[workspace] '{name}' already exists -- reusing ({ws_id})")
        return ws_id
    if not resp.ok:
        raise RuntimeError(f"create workspace -> {resp.status_code}\n{resp.text}")
    ws_id = resp.json()["data"]["id"]
    print(f"[workspace] created '{name}' ({ws_id})")
    return ws_id


# --------------------------------------------------------------------------- #
# 3. Configuration version + upload + run
# --------------------------------------------------------------------------- #
def _build_tarball(files: dict) -> bytes:
    """Pack {filename: content} into an in-memory .tar.gz.

    The .tf files must be at the ROOT of the archive (no parent directory).
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for fname, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name=fname)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def create_configuration_version(ws_id):
    """Create a config version. Returns (cv_id, upload_url)."""
    payload = {
        "data": {
            "type": "configuration-versions",
            "attributes": {
                # We trigger the run ourselves in create_run(); don't auto-queue.
                "auto-queue-runs": False,
            },
        }
    }
    resp = _request(
        "POST", f"/workspaces/{ws_id}/configuration-versions", json=payload
    )
    data = resp.json()["data"]
    cv_id = data["id"]
    upload_url = data["attributes"]["upload-url"]
    print(f"[config]    created configuration version ({cv_id})")
    return cv_id, upload_url


def upload_configuration(upload_url, files):
    """PUT the tar.gz to the upload URL returned by the config version."""
    tarball = _build_tarball(files)
    resp = SESSION.put(
        upload_url,
        headers={"Content-Type": "application/octet-stream"},
        data=tarball,
    )
    if not resp.ok:
        raise RuntimeError(f"upload config -> {resp.status_code}\n{resp.text}")
    print(f"[config]    uploaded {len(tarball)} bytes of config")


def wait_for_configuration_version(cv_id, timeout=120, interval=2):
    """Poll a configuration version until TFE finishes processing the upload.

    After the tarball is PUT, TFE ingests/validates it asynchronously. A run
    can only be created once status == 'uploaded'. Statuses:
      pending -> fetching -> uploaded   (ready)
                          -> errored     (failed)
    """
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = _request("GET", f"/configuration-versions/{cv_id}")
        status = resp.json()["data"]["attributes"]["status"]
        if status != last:
            print(f"[config]    cv status: {status}")
            last = status
        if status == "uploaded":
            return status
        if status == "errored":
            raise RuntimeError(f"configuration version {cv_id} failed processing")
        time.sleep(interval)
    raise RuntimeError(
        f"timed out waiting for config version {cv_id} (last status: {last})"
    )


def create_run(ws_id, cv_id, message="Triggered via API"):
    """Create a run against a workspace + configuration version. Returns run ID."""
    payload = {
        "data": {
            "type": "runs",
            "attributes": {"message": message},
            "relationships": {
                "workspace": {
                    "data": {"type": "workspaces", "id": ws_id}
                },
                "configuration-version": {
                    "data": {"type": "configuration-versions", "id": cv_id}
                },
            },
        }
    }
    resp = _request("POST", "/runs", json=payload)
    run_id = resp.json()["data"]["id"]
    print(f"[run]       created run ({run_id})")
    return run_id


def wait_for_run(run_id, timeout=300, interval=5):
    """Poll a run until it reaches a terminal/awaiting state."""
    terminal = {
        "planned", "planned_and_finished", "applied", "errored",
        "canceled", "discarded", "policy_checked", "policy_override",
        "cost_estimated", "policy_soft_failed", "post_plan_completed",
    }
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = _request("GET", f"/runs/{run_id}")
        status = resp.json()["data"]["attributes"]["status"]
        if status != last:
            print(f"[run]       status: {status}")
            last = status
        if status in terminal:
            return status
        time.sleep(interval)
    print(f"[run]       timed out waiting (last status: {last})")
    return last


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    if not TOKEN:
        sys.exit("ERROR: set TFE_TOKEN environment variable")

    print(f"Target: {BASE_URL}\n")

    org = create_organization(ORG_NAME, ORG_EMAIL)
    ws_id = create_workspace(org, WORKSPACE_NAME)

    cv_id, upload_url = create_configuration_version(ws_id)
    upload_configuration(upload_url, TF_CONFIG)
    wait_for_configuration_version(cv_id)
    run_id = create_run(ws_id, cv_id)

    wait_for_run(run_id)

    run_url = f"https://{HOSTNAME}/app/{org}/workspaces/{WORKSPACE_NAME}/runs/{run_id}"
    print(f"\nDone. View the run at:\n  {run_url}")


if __name__ == "__main__":
    main()
