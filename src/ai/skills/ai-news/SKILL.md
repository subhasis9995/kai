---
name: ai-news
description: fetch and summarise the latest AI news and research (arXiv, Hugging Face papers, Hacker News, lab blogs)
when_to_use: the user asks for AI news, new papers, model releases or research updates
examples: latest AI news | new papers this week | what did the AI labs release
triggers: \b(?:latest|new|recent)\b.{0,15}\bai\b.{0,15}\b(?:news|papers?|releases?)\b
tools: web_search, read_page
---
# AI news
1. Gather items from arXiv cs.AI/cs.CL, Hugging Face daily papers, Hacker News (LLM) and lab blogs (OpenAI, DeepMind, Hugging Face).
2. Drop items older than 48h, merge duplicates by URL and near-identical title.
3. Rank: lab posts first, then popular papers / community posts, then plain arXiv.
4. Summarise ONLY the fetched text: one gist per item, never invent results or numbers.
5. Show a digest card plus the top items, each with its source link.
Runs daily via the scheduler; ask "/ai" in chat to refresh now.
