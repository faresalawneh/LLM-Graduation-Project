INFERSCOPE    GP2 writing kit

1   Distribute
Keep Master.docx and slots.json unchanged. Master.pdf previews the ID locations. Give each writer their own named DOCX and matching prompt. Provide the approved GP1 requirements, the repo and relevant evidence separately. Personal records and signatures require human confirmation. Read Team-and-AI-Guide.pdf before editing. Keep the prompts and evidence logs outside the final report.

2   Edit
Each writer sees the complete template. Fares uses -F, Mahmoud -M and Abdelrahman -A. Find your suffix in Word. Keep all START and END lines, source notes, row IDs, headings and the original Arabic page intact. Replace Write here. with plain paragraphs. Replace image placeholders with a single inline PNG or JPEG. Replace the ellipses in your table cells, retaining the first-line tag. Duplicate your tagged row for each additional entry. Use plain URLs. Turn off automatic hyperlink formatting and tracked changes. Do not refresh fields until after merging.

Each GP1 ID goes to a single writer. Use the same ID across all four requirements tables. Agree on overlaps before writing. The suggested word targets allocate space, not grading points. The abstract must total at most 150 words. Conditional omissions and evidence gaps are explained in each prompt.

3   Check and merge
Use Python 3.10+ with python-docx 1.2.0. In the extracted folder, install the dependency if needed with
python -m pip install python-docx==1.2.0

For a single returned copy, use the appropriate first name
python check.py Fares
python check.py Mahmoud
python check.py Abdelrahman

Keep copies of the empty files. Place all three edited copies beside merge.py with their original filenames and run
python merge.py

The script reconstructs Review.docx from Master.docx and the assigned content. It stops on unfinished fields, inconsistent tracked IDs, many unauthorized text edits, and missing markers. It does not overwrite an existing review. The three empty forms intentionally fail. Generic gap markers use [GAP: missing evidence]. The script checks document structure and selected text, not the truth of claims, exact styles, or completeness against GP1. It does not transfer comments, citations as fields, embedded files, text formatting, or extra content outside the supported fields.

4   Review
Read the merged prose and remove duplication. Compare every ID to the actual GP1 report, verify citations and renumber IEEE references, check diagram captions and review omissions. Complete the cover, programme, names, IDs, dates, approvals and signatures using official records. Check the original Arabic form. Refresh fields in Word and check page breaks, tables and the 20–30 page target for chapters 1 through 6. Export a submission PDF only after all three writers review the draft.
