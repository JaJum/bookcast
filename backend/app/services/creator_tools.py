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
    theme = (run.request or {}).get('theme', '')
    files = {'文案.txt': clean_script(draft) + '\n', '字幕.srt': make_srt(draft),
             '分镜表.md': storyboard_markdown(build_storyboard(draft, theme), theme)}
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


# --- Storyboard (#25): one shot per spoken sentence, no extra LLM call. ---
_SHOT_ROTATION = ('中景', '近景', '全景', '特写', '空镜转场')
_SHOT_CUES = (
    (('？', '?'), '人物特写', '人物面部特写，眼神直视镜头，情绪拉满'),
    (('“', '”', '"'), '对话近景', '人物侧脸近景，仿佛正在说出这句话'),
    (('年', '岁', '小时候', '那时', '曾经', '后来'), '时光空镜', '旧照片质感的年代空镜，缓慢推镜'),
    (('死', '杀', '血', '战', '逃', '灭'), '紧张全景', '压抑色调全景，人物渺小、环境压迫'),
    (('笑', '哭', '泪', '爱', '恨'), '情绪特写', '情绪特写，浅景深，背景虚化'),
)


def _shot_for(line: str, index: int) -> tuple[str, str]:
    for cues, shot, visual in _SHOT_CUES:
        if any(cue in line for cue in cues):
            return shot, visual
    shot = _SHOT_ROTATION[index % len(_SHOT_ROTATION)]
    return shot, f'{shot}呈现这一句的场景，主体清晰、留白给字幕'


def build_storyboard(content: str, theme: str = '', book_title: str = '') -> list[dict]:
    """Per-sentence shots: visual description + image prompt + timing.

    Deterministic (cue words + shot rotation) so it is instant, free and
    never fails; prompts carry theme/book so generators stay on-subject.
    """
    subject = theme or book_title or '主人公'
    rows, start = [], 0.0
    for index, line in enumerate(split_sentences(content)):
        duration = round(line_seconds(line), 1)
        shot, visual = _shot_for(line, index)
        rows.append({
            'index': index + 1,
            'start': round(start, 1), 'end': round(start + duration, 1),
            'duration_seconds': duration,
            'line': line, 'shot': shot,
            'visual': f'{visual}；画面内容呼应口播：「{line[:40]}」',
            'image_prompt': (f'{subject}, {shot}, cinematic still illustrating: {line[:80]}, '
                             'vertical 9:16 composition, dramatic lighting, '
                             f"{['low angle','over-shoulder','silhouette','aerial view','close detail'][index % 5]}, rich detail, no text, no watermark"),
        })
        start += duration
    return rows


def storyboard_markdown(rows: list[dict], theme: str = '') -> str:
    lines = [f'# 分镜表{("：" + theme) if theme else ""}', '',
             '| # | 时间 | 时长 | 口播句 | 景别 | 画面描述 | 生图提示词 |',
             '|---|---|---|---|---|---|---|']
    for row in rows:
        cells = [str(row['index']), f"{row['start']:.1f}–{row['end']:.1f}s",
                 f"{row['duration_seconds']:.1f}s", row['line'], row['shot'],
                 row['visual'], row['image_prompt']]
        lines.append('| ' + ' | '.join(c.replace('|', '｜').replace('\n', ' ') for c in cells) + ' |')
    return '\n'.join(lines) + '\n'


def storyboard_csv(rows: list[dict]) -> str:
    import csv
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(['index', 'start', 'end', 'duration_seconds', 'line', 'shot', 'visual', 'image_prompt'])
    for row in rows:
        writer.writerow([row[key] for key in
                         ('index', 'start', 'end', 'duration_seconds', 'line', 'shot', 'visual', 'image_prompt')])
    return buffer.getvalue()
