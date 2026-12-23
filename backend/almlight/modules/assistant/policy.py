"""Which language models a project may use.

A project whose model sets ``semantics.local_models_only`` refuses cloud models: for the assistant chat and for
derivation proposals from a language model (docs/19, docs/24). A cloud model is then neither offered nor accepted, and a
conversation that was started with one stops with a clear message. Default: every configured model is allowed.
"""

from __future__ import annotations

from almlight.core.errors import ValidationFailed
from almlight.modules.assistant import llm
from almlight.modules.projects.models import Project

NONE_LOCAL = ("This project allows local language models only, and none is available — start the local model "
              "server or ask a manager")


def local_only(project: Project) -> bool:
    return bool(project.model.semantics.local_models_only)


def allowed(project: Project) -> list[llm.Model]:
    """The models this project may use, the default first."""
    found = llm.models()
    return [m for m in found if m.local] if local_only(project) else found


def enabled(project: Project) -> bool:
    return bool(allowed(project))


def refuse_cloud(project: Project, model_id: str | None) -> None:
    """Raise when ``model_id`` names a model that runs outside this installation and the project forbids that."""
    if model_id and local_only(project) and any(m.id == model_id and not m.local for m in llm.models()):
        raise ValidationFailed(f"This project allows local language models only; '{model_id}' runs outside this "
                               "installation")


def resolve(project: Project, model_id: str | None) -> llm.Model | None:
    """The model of a conversation or run. A forbidden cloud model is refused; a model that is gone (a removed tag)
    falls back to the default, like ``llm.resolve``."""
    refuse_cloud(project, model_id)
    available = allowed(project)
    if not available:
        return None
    return next((m for m in available if m.id == model_id), available[0])


def require(project: Project, model_id: str | None) -> llm.Model:
    """The model of a derivation run: the chosen one or the default, never silently another one."""
    refuse_cloud(project, model_id)
    available = allowed(project)
    if not available:
        raise ValidationFailed(NONE_LOCAL if local_only(project) else
                               "The AI assistant is not configured on this installation "
                               "(endpoint, key and deployment of the language model are missing)")
    if model_id is None:
        return available[0]
    chosen = next((m for m in available if m.id == model_id), None)
    if chosen is None:
        raise ValidationFailed(f"The language model '{model_id}' is not available in this installation")
    return chosen
