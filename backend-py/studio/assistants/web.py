"""REST endpoints for the assistants. ``worker_routes`` is for the worker program."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response

from studio.assistants.internal.helpers import AssistantInfo
from studio.assistants.internal.service import AskRequest, AssistantService, QuestionResult, QuestionView
from studio.assistants.known import KnownCause
from studio.shared.models import ApiModel
from studio.workflow import Advice
from studio.workforce import WorkerRegistry


class DefinitionRequest(ApiModel):
    definition: dict[str, Any]


def tenant_routes(router: APIRouter, assistants: AssistantService) -> None:
    @router.get("/assistants")
    def list_assistants() -> list[AssistantInfo]:
        """What each assistant is for, sees, may do and delivers."""
        return assistants.assistants()

    @router.post("/assistants/{key}/questions", status_code=201)
    def ask_assistant(key: str, request: AskRequest) -> QuestionView:
        return assistants.ask(key, request)

    @router.get("/assistant-questions")
    def my_questions(subjectId: UUID) -> list[QuestionView]:
        return assistants.mine(subjectId)

    @router.get("/assistant-questions/{question_id}")
    def get_question(question_id: UUID) -> QuestionView:
        return assistants.get(question_id)

    @router.get("/executions/{execution_id}/known-cause")
    def get_known_cause(execution_id: UUID) -> KnownCause | None:
        return assistants.cause(execution_id)

    @router.post("/automations/{automation_id}/workflow/advice")
    def workflow_advice(automation_id: UUID, request: DefinitionRequest) -> list[Advice]:
        """Recommendations by rules, without a language model."""
        return assistants.advice(automation_id, request.definition)


def worker_routes(router: APIRouter, assistants: AssistantService, workers: WorkerRegistry) -> None:
    @router.post("/questions/{question_id}/credential")
    def question_credential(question_id: UUID, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return assistants.credential(workers.current(), question_id).for_worker()

    @router.post("/questions/{question_id}/result", status_code=204)
    def question_result(question_id: UUID, request: QuestionResult) -> None:
        assistants.finish(workers.current(), question_id, request)
