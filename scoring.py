"""Validated model output and deterministic rubric arithmetic."""
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Rating = Annotated[int, Field(ge=0, le=5)] | None


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_key")
    return obj


def parse_object(text):
    """Accept one JSON object, optionally fenced. Never invent missing fields."""
    text = text.strip().removeprefix("\ufeff").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S)
    if fenced:
        text = fenced[1]
    if not text:
        raise ValueError("empty_response")
    data = json.loads(text, object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError("expected_object")
    return data


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @classmethod
    def from_response(cls, text):
        return cls.model_validate(parse_object(text))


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


DetailText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Requirement(StrictModel):
    requirement: DetailText
    status: Literal["MET", "NOT_MET", "UNKNOWN"]


class Ratings(StrictModel):
    best_matching_role: Text | None
    confidence: Literal["low", "medium", "high"]
    eligibility: Literal["MET", "NOT_MET", "UNKNOWN"]
    scores: Scores


class Assessment(Ratings):
    job_title: Text
    overall_score: int = Field(ge=0, le=100)
    recommendation: Text


class Explanation(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    strengths: list[DetailText] = Field(max_length=3)
    skill_gaps: list[DetailText] = Field(max_length=3)
    mandatory_requirements: list[Requirement] = Field(max_length=4)

    @classmethod
    def brief_schema(cls):
        schema = cls.model_json_schema()
        fields = schema["properties"]
        fields["reason"]["maxLength"] = 140
        for key in ("strengths", "skill_gaps", "mandatory_requirements"):
            fields[key]["maxItems"] = 1
        return schema


def validate_assessment(text, job, roles):
    ratings = Ratings.from_response(text)
    if roles and ratings.best_matching_role not in roles:
        raise ValueError("Expected one preferred role")
    if not roles and ratings.best_matching_role is not None:
        raise ValueError("No preferred roles supplied")
    scores = ratings.scores.model_dump()
    available = {k: w for k, w in WEIGHTS.items() if scores[k] is not None}
    if not available:
        raise ValueError("No applicable criteria")
    points = sum(scores[k] * w for k, w in available.items())
    overall = round(20 * points / sum(available.values()))
    if not job.get("description"):
        ratings.confidence = "low"
    return Assessment(**ratings.model_dump(), job_title=job["title"].strip(),
                      overall_score=overall, recommendation=next(
                          label for floor, label in BANDS if overall >= floor))
