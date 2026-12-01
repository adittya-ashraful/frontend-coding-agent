# Frontend Coding Agent — Terminal UI (`tui/`)

Full-featured streaming Terminal User Interface built on [Textual](https://textual.textualize.io/), Rich, and `langgraph-sdk`.

## Features

- **Real-Time Streaming Chat**: Live token-by-token LLM output, sub-agent progress (`designer`, `image-researcher`), and Markdown rendering.
- **Expandable Tool Activity Cards**: Collapsible status cards for `write_file`, `edit_file`, `write_todos`, `task` (sub-agents), `build_app`, and `start_preview_server`.
- **Collapsible Tasks Right Panel (`Ctrl+T`)**: Live task progress bar with *In Progress*, *Pending*, and *Completed* sections.
- **Host Preview Link Bar**: Displays the live `http://localhost:300x` Vite preview URL running on the host machine with shortcuts to open in browser (`o`), copy URL (`c`), inspect Vite logs (`l`), stop (`x`), or send errors to AI (`Shift+F`).
- **Project `.zip` Download (`Ctrl+E` / `/download`)**: Exports generated `/app/*` files into a clean `<project-slug>.zip` archive in `~/Downloads` (or custom path).

## Quick Start

1. Start the LangGraph backend in Terminal 1:
   ```bash
   cd agent
   .venv/bin/python -m langgraph_cli dev
   ```

2. Run the TUI in Terminal 2:
   ```bash
   cd tui
   .venv/bin/frontend-tui
   ```
