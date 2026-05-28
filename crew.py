"""Three-agent research crew: Researcher -> Analyst -> Writer."""

from __future__ import annotations

import os

from crewai import LLM, Agent, Crew, Process, Task


def _llm() -> LLM:
    return LLM(
        model=os.environ.get("MODEL", "gpt-4o-mini"),
        api_key=os.environ["OPENAI_API_KEY"],
        temperature=0.4,
    )


def build_crew(topic: str) -> Crew:
    llm = _llm()

    researcher = Agent(
        role="Researcher",
        goal=f"Gather concrete, factual material about: {topic}",
        backstory=(
            "You are an analyst who pulls together raw facts, names, dates, "
            "and numbers on a topic. You write in dense bullet lists and "
            "never speculate."
        ),
        llm=llm,
        allow_delegation=False,
        verbose=True,
    )

    analyst = Agent(
        role="Analyst",
        goal="Distill research notes into the three sharpest insights",
        backstory=(
            "You read research notes and pull out the three insights that "
            "matter most. You discard noise. You explain each insight in "
            "two sentences."
        ),
        llm=llm,
        allow_delegation=False,
        verbose=True,
    )

    writer = Agent(
        role="Writer",
        goal="Turn the analyst's insights into a polished one-page briefing",
        backstory=(
            "You write executive briefings. You open with a one-sentence "
            "summary, then expand each insight with concrete supporting "
            "evidence. You never use jargon."
        ),
        llm=llm,
        allow_delegation=False,
        verbose=True,
    )

    research_task = Task(
        description=(
            f"Collect a tight set of facts about: {topic}. "
            "Aim for 8 to 12 bullet points. Each bullet should be a single "
            "fact with a year or named source where possible."
        ),
        expected_output="A bullet list of facts.",
        agent=researcher,
    )

    analysis_task = Task(
        description=(
            "Read the research notes. Pick the three insights that "
            "matter most to a builder evaluating this space. For each "
            "insight, write two sentences."
        ),
        expected_output="Three numbered insights, two sentences each.",
        agent=analyst,
        context=[research_task],
    )

    writing_task = Task(
        description=(
            "Write a one-page briefing for a busy engineering leader. "
            "Open with a one-sentence summary. Then expand each of the "
            "three insights with supporting evidence drawn from the "
            "research notes. Plain language only."
        ),
        expected_output="A one-page briefing in markdown.",
        agent=writer,
        context=[research_task, analysis_task],
    )

    return Crew(
        agents=[researcher, analyst, writer],
        tasks=[research_task, analysis_task, writing_task],
        process=Process.sequential,
        verbose=True,
    )
