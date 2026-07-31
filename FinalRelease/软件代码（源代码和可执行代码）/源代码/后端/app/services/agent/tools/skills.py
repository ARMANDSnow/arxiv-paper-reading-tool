from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .registry import SkillLoadInput, AgentToolContext


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    name: str
    description: str
    version: str
    filename: str


_SKILLS = {
    "paper_research": SkillDefinition(
        name="paper_research",
        description="Strategies for scoped paper discovery, screening, reading, and evidence-aware synthesis.",
        version="1",
        filename="paper_research.md",
    )
}


def skill_catalog() -> list[dict[str, str]]:
    return [
        {"name": item.name, "description": item.description, "version": item.version}
        for item in _SKILLS.values()
    ]


def _load_skill(context: AgentToolContext, payload: SkillLoadInput) -> dict[str, Any]:
    definition = _SKILLS.get(payload.name)
    if definition is None:
        return {"error": "skill_not_found", "available_skills": skill_catalog()}
    skill_path = Path(__file__).parent.parent / "skills" / definition.filename
    content = skill_path.read_text(encoding="utf-8")
    context.loaded_skills.add(definition.name)
    return {
        "name": definition.name,
        "version": definition.version,
        "description": definition.description,
        "content": content,
    }
