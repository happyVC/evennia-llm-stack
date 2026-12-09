from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from llmagent.registry import registry
from llmagent.registry.service import LLMRegistryError


class Command(BaseCommand):
    help = "Plan or apply the idempotent LLM model-registry bootstrap."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["bootstrap"])
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            "--plan",
            action="store_true",
            help="Print the plan without writing (default).",
        )
        mode.add_argument(
            "--apply",
            action="store_true",
            help="Apply a conflict-free plan atomically.",
        )

    def handle(self, *args, **options):
        try:
            result = registry.bootstrap(apply=bool(options["apply"]))
        except LLMRegistryError as err:
            raise CommandError(str(err)) from None
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
