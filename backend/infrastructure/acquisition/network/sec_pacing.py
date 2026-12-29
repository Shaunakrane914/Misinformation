"""Shared SEC request spacing within the existing cooperative deadline."""
from backend.infrastructure.acquisition.network.budget import remaining_timeout
from backend.infrastructure.acquisition.network.host_control import wait_for_host_slot


def wait_for_sec_slot():
    wait_for_host_slot("sec.gov", min_interval=0.12, max_wait=remaining_timeout(5.0))
