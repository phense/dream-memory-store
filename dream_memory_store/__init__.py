"""Dream-Memory-Store: local memory stores plus dreaming.

A memory store is a directory of small Markdown files that agents read and write with their
ordinary file tools. A dream reads a store and past session transcripts and writes a
reorganized store. The design follows Anthropic's Claude Managed Agents memory stores and
Dreams, run locally through the Claude Code CLI on the local Claude account.
"""

__version__ = "0.1.0"
