"AEM Prototype 1" is a local-first markdown magazine generator.

A magazine issue is composed of articles and a "magazine prompt": 
- each article has a specific format, sources and topic
- each article is written by specific author 
- each author has its specific style
- the magazine prompt gives general direction about wording, coherence etc.

Internally, "AEM Prototype 1" is a PydanticAI agent pipeline + a Rich CLI
- mapper agent (IBM Granite): decides the general magazine topics and dispatches prompts to writer agents
- writer agent (Gemma 12B QAT): writes an article with an "article prompt" (containing topic, sources, article format, author voice). 
- reducer agent (IBM Granite): starts once it gathers all the writer agents output. Creates the whole magazine from the generated articles in markdown format.
Important: the pipeline is linear. If there are 2 articles, you must execute mapper, writer 1, writer 2, then reducer. Don't execute writers in parallel because the program will be run on a small 8GB VRAM LMstudio machine.

About the article prompt
Before the writer agent can write the article, "AEM Prototype 1" must consolidate the article prompt from various parts.
"""
Write an article about {input.topic} ({input.keywords}).
You write as {author.prompt}.
Main sources (visit websites): {input.sources}
The article should follow this format: {format.prompt}
The article should also follow the editorial requirements: {magazine.prompt}
"""

About the Rich CLI
- new magazine: the user must choose the magazine name. A blank magazine prompt is created in the magazine directory.
- list magazine: list of all magazines. Display {magazine.name} and {magazine.prompt}
- delete magazine: Big warning when deleting a magazine because it will delete all its issues on db.
- new issue: the user must first choose the number of articles. For each article, the user can submit the sources in 2 ways: list of keywords, list of urls. At least 1 list must be filled. Important: the user cannot choose the author voices or the article format! That's the job of the mapper agent.
- list issues: list previously generated issues (issue number, working directory, sources, chosen authors and article formats)
- delete issue: delete an issue from the database & working directory
- generate issue: launch the agent pipeline for this issue. This will create files into the issue working directory. Log the generation steps. The CLI must also have status updates. 
- generate issue (dry-run): just output the article prompts for each article in the issue. Generate nothing.
- list author prompt: the list of available author prompts. Display {author.name} and {author.prompt}
- list format prompt: the list of available formats prompts. Display {format.name} and {format.prompt}

About the storage system
- Database: sqlite db. There must be a system to handle migrations. Important: the generated markdown files are NOT stored into the DB but in the filesystem (see working directory). The article prompts are in the DB, though.
- Working directory: use <magazine>/<issue> directory structure. The magazine prompt is saved into the magazine directory root. The final markdown file and the log file for an issue is saved into the issue directory.
- Author directory: the author prompt files cannot be created/edited in the CLI (you can only list them). They are in a generic, specific directory. {author.name} is the file name. {author.prompt} is the file content. Don't take into account empty files.
- Format directory: the format prompt files cannot be created/edited in the CLI (you can only list them). They are in a generic, specific directory. {format.name} is the file name. {format.prompt} is the file content. Don't take into account empty files.

Technical specs
- Use Rich + argparse for CLI, PydanticAI + asyncio for the agent pipeline, logging to help debug the generation, and Dataclasses. Dotenv for managing .env files for deployment.
- SQLITE database
- The program must run in a venv or in a Docker image

Stubs to use for testing:
- magazine.name: "AI Explain Magazine"
- magazine.prompt: "tech magazine"
- author1.name: "it-teacher"
- author1.prompt: "very technical: uses IT/programming comparisons, creates code blocks to explain concepts. References design patterns, architecture and computing principles."
- author2.name: "golden-retriever"
- author2.prompt: "high-energy, very optimist. Uses simple and friendly language, not always correct language because it often barks or use 'doge speak'. But very efficient as breaking down things into very simple concepts."
- format1.name: "terminology"
- format1.prompt: "Write a small blurb about the topic and its stakes. Then, break the topic into 10 technical words and explain them 1 by 1. 150 words for the intro blurb, 100 words for each definition."
- format2.name: "deep-dive"
- format2.prompt: "A long-form investigative piece divided in 3 subparts (don't pub 'subpart 1, 2' into the text, create your own subtitles according to the context). Subpart 1: the article must answer the basic who, what, when, where, why and how about the topic (answer organically). subpart 2: deep dive into the topic (apply concepts, debunk rumors, add details). subpart 3: question the subject, open on future insights."