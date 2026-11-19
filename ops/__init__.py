"""The operation registry (registry.py), how a caller runs an operation (runner.py), and the operations by domain.

Importing the package declares every operation in REGISTRY. To add one, write a function in the module of its domain
(a new domain: a new module, listed in DOMAINS); see registry.py for the conventions.
"""
import importlib

from ops.registry import REGISTRY, Image, Operation, Registry, Resource, operation, resource
from ops.runner import direct_submit, error_json, follow_job, invoke, read_resource

DOMAINS = ("project", "asset", "player", "render", "engine", "job", "docs")

for _domain in DOMAINS:
    importlib.import_module(f"ops.{_domain}")
