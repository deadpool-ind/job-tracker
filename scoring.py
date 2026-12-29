"""Validated model output and deterministic rubric arithmetic."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Rating = Annotated[int, Field(ge=0, le=5)] | None


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Scores(StrictModel):
    technical_skills: Rating
    relevant_experience: Rating
    role_alignment: Rating
    projects_achievements: Rating
    seniority_alignment: Rating
    domain_knowledge: Rating
    location_preferences: Rating
    education: Rating


WEIGHTS = dict(technical_skills=25, relevant_experience=20, role_alignment=15,
               projects_achievements=15, seniority_alignment=10,
               domain_knowledge=5, location_preferences=5, education=5)
BANDS = [(90, "EXCELLENT_MATCH"), (80, "STRONG_MATCH"), (70, "GOOD_MATCH"),
         (60, "STRETCH_OPPORTUNITY"), (40, "LOW_RELEVANCE"), (0, "POOR_MATCH")]


class Requirement(StrictModel):
    requirement: Text
    status: Literal["MET", "NOT_MET", "UNKNOWN"]


class Assessment(StrictModel):
    job_title: Text
    best_matching_role: Text | None
    overall_score: int = Field(ge=0, le=100)
    confidence: Literal["low", "medium", "high"]
    recommendation: Literal["EXCELLENT_MATCH", "STRONG_MATCH", "GOOD_MATCH",
                            "STRETCH_OPPORTUNITY", "LOW_RELEVANCE", "POOR_MATCH"]
    scores: Scores
    strengths: list[Text]
    skill_gaps: list[Text]
    mandatory_requirements: list[Requirement]
    reason: Text


FORMAT = {"type": "json_schema", "json_schema": {
    "name": "job_assessment", "strict": True, "schema": Assessment.model_json_schema()}}


def validate_assessment(text, job, roles):
    assessment = Assessment.model_validate_json(text)
    if assessment.job_title != job["title"].strip():
        raise ValueError("Unexpected listing title")
    if roles and assessment.best_matching_role not in roles:
        raise ValueError("Expected one preferred role")
    scores = assessment.scores.model_dump()
    available = {k: w for k, w in WEIGHTS.items() if scores[k] is not None}
    if not available:
        raise ValueError("No applicable criteria")
    points = sum(scores[k] * w for k, w in available.items())
    overall = round(20 * points / sum(available.values()))
    assessment.overall_score = overall
    assessment.recommendation = next(label for floor, label in BANDS if overall >= floor)
    if not job.get("description"):
        assessment.confidence = "low"
    return assessment
