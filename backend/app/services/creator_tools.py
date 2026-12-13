"""Creator-facing exports: clean script, subtitles, publish pack, batch zip.

Pure functions over a run's stored request/result dicts so exports work
for any finished (or partially finished) run without extra LLM calls.
"""
import io
import json
import re
import zipfile

ROLE_LABEL = re.compile(r'^[^：:\n]{1,12}[：:]\s*', re.M)
SENTENCE_SPLIT = re.compile(r'(?<=[。！？…!?])\s*|\n+')
CHARS_PER_SECOND = 4.2  # matches the frontend SRT estimate
MIN_LINE_SECONDS = 1.2


def clean_script(content: str) -> str:
    """Strip speaker labels and citation markers, keep spoken text."""
    text = ROLE_LABEL.sub('', content or '')
    text = re.sub(r'\[\d+(?:\s*[,，、]\s*\d+)*\]', '', text)
    return text.strip()


def split_sentences(content: str) -> list[str]:
    return [s.strip() for s in SENTENCE_SPLIT.split(clean_script(content)) if s.strip()]


def line_seconds(line: str) -> float:
    return max(MIN_LINE_SECONDS, len(line) / CHARS_PER_SECOND)


def _srt_time(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f'{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}'


def make_srt(content: str) -> str:
    blocks, start = [], 0.0
    for index, line in enumerate(split_sentences(content), 1):
        duration = line_seconds(line)
        blocks.append(f'{index}\n{_srt_time(start)} --> {_srt_time(start + duration)}\n{line}\n')
        start += duration
    return '\n'.join(blocks)


def publish_pack_markdown(pack: dict) -> str:
    hashtags = ' '.join(tag if str(tag).startswith('#') else f'#{tag}'
                         for tag in pack.get('hashtags') or [])
    lines = [f"# {pack.get('title') or '发布包'}", '']
    for label, key in (('封面大字', 'cover_text'), ('简介', 'description'),
                       ('置顶评论', 'pinned_comment'), ('封面图提示词', 'cover_prompt'),
                       ('下一期推荐', 'next_episode')):
        if pack.get(key):
            lines += [f'**{label}：**{pack[key]}', '']
    if hashtags:
        lines += [f'**话题：**{hashtags}', '']
    if pack.get('voice_notes'):
        lines += ['**配音情绪：**' + '；'.join(
            f"「{v.get('line', '')}」{v.get('note', '')}" for v in pack['voice_notes']), '']
    if pack.get('series_plan'):
        lines += ['## 合集连载规划', '']
        lines += [f"- {ep.get('theme', '')}：{ep.get('hook', '')}" for ep in pack['series_plan']]
    return '\n'.join(lines).strip() + '\n'


def safe_name(name: str, fallback: str = 'episode') -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', '-', (name or '').strip()).strip('-')
    return cleaned[:60] or fallback


def latest_draft(result: dict | None) -> str:
    drafts = (result or {}).get('drafts') or []
    return drafts[-1].get('content', '') if drafts else ''


def episode_files(run) -> dict[str, str]:
    """Exportable files for one run, keyed by filename."""
    result = run.result or {}
    draft = latest_draft(result)
    if not draft:
        return {'状态.txt': f'状态：{run.status}\n{run.current_step or ""}\n{run.error_message or ""}\n'}
    files = {'文案.txt': clean_script(draft) + '\n', '字幕.srt': make_srt(draft)}
    pack = result.get('publish_pack')
    if pack:
        files['发布包.md'] = publish_pack_markdown(pack)
        files['发布包.json'] = json.dumps(pack, ensure_ascii=False, indent=2)
    return files


def batch_zip(runs) -> bytes:
    """Whole-series zip: one folder per episode plus a manifest."""
    buffer = io.BytesIO()
    manifest = ['# 合集清单', '']
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for run in runs:
            index = (run.batch_index or 0) + 1
            theme = (run.request or {}).get('theme') or f'第{index}集'
            folder = f'{index:02d}-{safe_name(theme)}'
            for name, text in episode_files(run).items():
                archive.writestr(f'{folder}/{name}', text)
            manifest.append(f'- {index:02d} {theme}（{run.status}）')
        archive.writestr('合集清单.md', '\n'.join(manifest) + '\n')
    return buffer.getvalue()


def run_zip(run) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, text in episode_files(run).items():
            archive.writestr(name, text)
    return buffer.getvalue()
