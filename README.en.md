<div align="center">

# Homework Grading Assistant

**One sentence, and an AI agent drafts grades for the whole class. Names stay on the teacher's computer, and the teacher has the final say.**

[Watch the 2-minute film (Chinese captions)](https://boyinslps.github.io/homework-grading-assistant/)　·　[繁體中文](README.md)

<a href="https://boyinslps.github.io/homework-grading-assistant/"><img src="docs/media/preview.gif" alt="Preview of the introduction film" width="880"></a>

</div>

## Why

I teach computer science at an elementary school in Taiwan. Work arrives as Word files, slide decks, posters, short videos and Scratch projects, and each one has to be opened, checked against the criteria and answered. Pasting them into a chatbot leaks student names, gives scores with no evidence, and is inconsistent from one run to the next. This tool addresses those three problems.

## What it does

- **Keeps names from the AI.** Works get random codes on import. The lookup table is encrypted locally with Windows DPAPI, and names visible in images are masked with local OCR.
- **Backs every score with evidence.** The agent only judges whether a criterion was met and must quote the work. The program verifies the quote exists, then calculates the score.
- **Leaves the decision to the teacher.** Uncertain items are listed first. Changing a rubric only re-grades the affected criteria.
- **Works with any MCP agent.** It exposes tools over the [Model Context Protocol](https://modelcontextprotocol.io) and stores no AI keys.
- **Reads many formats.** Word, PDF, PowerPoint, images, video and Scratch, from folders, Google Classroom or Canva links. New formats need one adapter file.

<img src="docs/media/evidence.webp" alt="Single-work view with highlighted evidence" width="880">

<sub>Real interface, fictional students and works.</sub>

## How it works

<img src="docs/media/flow.en.svg" alt="Collect, adapt, de-identify, let the AI agent judge over MCP, verify and score in code, teacher review" width="100%">

## Getting started

Requires Windows, Python 3.15 and an MCP-capable agent such as Claude Code. The interface and documentation are in Traditional Chinese.

```powershell
git clone https://github.com/boyinslps/homework-grading-assistant.git
cd homework-grading-assistant
.\安裝.bat
```

The installer prints a `claude mcp add` command to register the server. Put work in `收件匣\<assignment>\<class>\`, then ask the agent to grade it.

## Daily use

Double-click `啟動老師介面.bat` to open the teacher page in your browser (keep the console window open). The home page shows each class; from there you can manage the student roster, review and confirm scores, edit the rubric and request re-grading, and compute class grades. Filling scores into the Tainan City grade system always shows a preview first, and you press save in that system yourself.

## Limits

Grades are drafts and need teacher review. Faces, voices, nicknames and personal stories may still identify a student. Video is judged by its frames only, without speech transcription.

## License

[Apache License 2.0](LICENSE). Please keep the attribution in [NOTICE](NOTICE). Requirements, teaching design and acceptance by the author; code written in collaboration with Claude Code.

<div align="right">made by 資訊老師黃博胤</div>
