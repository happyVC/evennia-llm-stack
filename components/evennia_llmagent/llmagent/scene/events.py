from __future__ import annotations

from django.conf import settings
from django.utils.module_loading import import_string


def emit_scene_outcomes(outcomes):
    errors = []
    for dotted in tuple(
        getattr(settings, "LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS", ()) or ()
    ):
        try:
            callback = import_string(dotted)
            callback(tuple(dict(value) for value in outcomes))
        except Exception as err:
            errors.append(f"{dotted}: {err}")
    return tuple(errors)
