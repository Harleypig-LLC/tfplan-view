"""A compact, grouped view of one or more Terraform/OpenTofu plans."""

from importlib.metadata import version

# pyproject.toml is the one home of the version; bump it with `poetry version`.
__version__ = version("tfplan-view")
