"""The operation registry (registry.py), how a caller runs an operation (runner.py), the operations by domain and the
prompts (prompts.py).

Importing the package declares every operation, resource and prompt in REGISTRY. To add an operation, write a function
in the module of its domain (a new domain: a new module, listed in MODULES); see registry.py for the conventions.
"""
import importlib

from ops.registry import (REGISTRY, Image, Operation, Pending, Prompt, Registry, Resource, operation, prompt,
                          resource)
from ops.runner import direct_submit, error_json, follow_job, invoke, read_resource

# template.py also holds role.set
MODULES = ("project", "preferences", "engine", "asset", "text", "timeline", "layer", "custom", "animation", "template",
           "script", "camera", "player", "render", "preview", "rendering", "job", "archive", "docs", "prompts")

for _module in MODULES:
    importlib.import_module(f"ops.{_module}")
