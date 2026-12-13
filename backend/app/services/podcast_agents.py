"""A bounded AutoGen graph for evidence-based podcast dialogue drafts."""
import asyncio
import json
import logging
import re
from typing import Any, Dict, List

from autogen_agentchat.teams import DiGraphBuilder, GraphFlow
from autogen_core import CancellationToken, SingleThreadedAgentRuntime
from autogen_core.tools import FunctionTool

from app.services.llm_client import LLMClient
from app.core.prompt_safety import UNTRUSTED_NOTICE
from app.services.prompts import _writer_prompt, style_rule
from app.services.material_searcher import MaterialSearcherService
from app.services.podcast_audio import script_segments, speaker_labels
from app.services.research_agents import ResearchAgent
from app.services.review_pipeline import curate_review_sources, parse_model_json
from app.services.search_client import SearchClient

logger = logging.getLogger(__name__)
MAX_DRAFTS = 3  # Initial draft plus at most two revisions.
MAX_WRITER_SOURCES = 10
WRITER_SOURCE_EXCERPT_CHARS = 4000
MAX_PREVIOUS_SCRIPT_CHARS = 12000


def prepare_writer_sources(sources):
    """给 writer 的证据分级：summary 全文保留，excerpt 截断，page 来源优先。"""
    def priority(item):
        # 原文/专业评论优先于读者短评，避免稿件被豆瓣式二手评论带偏。
        if item.get('source_type') in ('professional_review', 'excerpt', 'original_text'):
            return 0
        return 1 if item.get('basis') == 'page' else 2
    ordered = sorted(sources or [], key=priority)
    rows = []
    for item in ordered[:MAX_WRITER_SOURCES]:
        row = dict(item)
        row['summary'] = item.get('summary') or ''
        row['excerpt'] = (item.get('excerpt') or '')[:WRITER_SOURCE_EXCERPT_CHARS]
        rows.append(row)
    return rows


def _section_minutes(section, fallback):
    try:
        minutes = float(section.get('minutes'))
    except (TypeError, ValueError):
        minutes = fallback
    return minutes if minutes > 0 else fallback


def _segment_max_tokens(minutes, language):
    """按口播分钟数估算单段 max_tokens，留 1.6 倍余量并限制在 2500-6000。

    下限 2500 是为推理型模型留的：思考过程也消耗 max_tokens，
    预算太小会出现正文为空（finish_reason=length）导致整段失败。
    """
    rate = 240 if language == 'zh' else 150
    return max(2500, min(6000, int(round(minutes * rate * 1.6)) + 1500))


def estimated_minutes(script):
    text = re.sub(r'\[\d+\]|#+', '', script)
    text = re.sub(r'(?m)^\s*(?:主持人|嘉宾\d*)\s*[：:]', '', text)
    chinese = len(re.findall(r'[\u3400-\u9fff]', text))
    english = len(re.findall(r'[A-Za-z]+(?:\'[A-Za-z]+)?', text))
    return round(chinese / 240 + english / 150, 1)


def normalize_citations(script):
    """Normalize common model citation forms to the UI's [source_id] form."""
    pattern = r'[\[【]\s*(?:来源\s*(?:ID)?\s*[:：]?\s*)?(\d+(?:\s*[,，、;；]\s*\d+)*)\s*[\]】]'
    return re.sub(pattern, lambda match: ''.join(f'[{number}]' for number in re.findall(r'\d+', match.group(1))), script, flags=re.I)


async def _json_completion(client, prompt, payload, max_tokens=1800, thinking='low'):
    budget = max_tokens
    for _ in range(3):
        try:
            response = await asyncio.wait_for(client.chat_completion([
                {"role": "system", "content": prompt + UNTRUSTED_NOTICE},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ], temperature=0.2, max_tokens=budget, thinking=thinking, json_mode=True), timeout=120)
            data = parse_model_json(response)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError, asyncio.TimeoutError) as error:
            logger.warning("Podcast agent JSON response failed: %s", type(error).__name__)
        budget = min(budget * 2, 12000)  # 推理模型思考耗尽预算时放大重试
    raise ValueError("Agent response was not valid JSON")


async def run_podcast_flow(request, *, client=None, search=None, on_step=None, checkpoint=None, on_checkpoint=None):
    # 抖音爆款：单人独白、2-3 分钟、命运反差高密度文案（对标无足鸟人物传形态）。
    douyin = request.get('format') == 'douyin'
    if douyin:
        request = {**request, 'speaker_count': 1, 'duration': min(max(int(request.get('duration') or 2), 2), 3)}
    speakers = speaker_labels(request.get('speaker_count', 2))
    language = request.get('language', 'zh')
    if language not in ('zh', 'en'):
        raise ValueError('播客文稿语言必须是中文或英文。')
    request = {**request, 'speaker_count': len(speakers), 'speakers': speakers, 'language': language,
               'format': 'douyin' if douyin else 'podcast'}
    client = client or LLMClient()
    writer_client = client if client.__class__.__name__ != 'LLMClient' else LLMClient(role='writer')
    search = search or SearchClient()
    on_step = on_step or (lambda step: asyncio.sleep(0))
    on_checkpoint = on_checkpoint or (lambda stage, state: asyncio.sleep(0))
    state = dict(request)
    if isinstance(checkpoint, dict):
        for key in ('plan', 'sources', 'evidence', 'warnings', 'screening_incomplete', 'drafts', 'reviews', 'feedback', 'decision', 'checkpoint_stage', 'manual_revision_target'):
            if key in checkpoint:
                state[key] = checkpoint[key]

    async def save_checkpoint(stage, state):
        state['checkpoint_stage'] = stage
        await on_checkpoint(stage, json.loads(json.dumps(state, ensure_ascii=False)))

    async def web_search(query: str) -> List[Dict[str, Any]]:
        """Search the configured SearchInfinity provider, with Tavily fallback."""
        return await search.search(query, max_results=5, raise_errors=True)

    search_tool = FunctionTool(web_search, description="搜索与书籍和播客主题相关的公开资料")

    async def planner(state):
        if state.get('plan'):
            return state
        await on_step("策划：制定主题、大纲和时长")
        douyin_rule = ('【抖音爆款模式】这是 2-3 分钟短视频人物/事件解读文案，不是播客：大纲只分 3-4 段，'
                       '按命运反差推进（本想安稳度日→被命运点名→关键抉择/名场面→余波金句收尾），'
                       '每段 focus 必须写出本段的命运反差点和要落的具体场景；立意一句话能当视频标题。'
                       '先读 source_briefs，把证据里的名场面、标志台词、命运转折（尤其神授/预言/信物类观众记忆锚点）逐个分配进各段 focus，'
                       '证据里有的标志性转折不许在大纲阶段就漏掉——大纲漏了，writer 就不会写。'
                       if state.get('format') == 'douyin' else '')
        prompt = ('你是播客策划。根据用户目标和已知书籍信息，严格按照 speakers 中的角色制定大纲；成稿语言为 language 指定的语言。'
                  + douyin_rule
                  + '单人节目规划独白；多人节目规划各角色的分工与自然交接。'
                  '给出核心立意、角色定位、分段内容及各段分钟数，总时长贴近目标。'
                  '立意要是一个有锋芒的判断或问题，不要写成书籍简介；第一段必须是钩子段（问题、反常识观点或具体场景），'
                  + ('最后一段金句收尾，不要安排观点交锋段，不要引入读者/评论观点。'
                     if state.get('format') == 'douyin' else
                     '中间至少安排一段观点交锋（不同读者/专业评论的对立看法），最后一段给出明确结论或留给听众的问题。')
                  + '每段 focus 写清本段要落的具体场景和命运反差点，不要只写主题词。'
                  '叙事结构学爆款解读：以剧情复述为骨架、观点穿插在情节里，不要脱离情节空谈主题；'
                  '若主题聚焦单个人物或单个事件（如人物传、某次行动），就按命运线/事件线推进：钩子场景→低谷或危机→关键抉择→高潮名场面→余波与评价，'
                  '每段落点在一个具体场景或抉择上，用人物命运留住听众。'
                  '主题不匹配不是错误，但不能假装已有证据；不得编造角色的真实身份或阅读经历。只输出JSON：'
                  '{"premise":"立意","roles":[{"speaker":"角色标签","purpose":"分工"}],'
                  '"outline":[{"title":"段落","minutes":2,"focus":"重点"}]}。')
        source_briefs = [{'title': x.get('title'), 'summary': (x.get('summary') or x.get('excerpt') or '')[:800]}
                         for x in (state.get('sources') or [])[:10]]
        plan = await _json_completion(client, prompt, {**{k: state.get(k) for k in ('book', 'theme', 'duration', 'audience', 'speakers', 'language')}, 'style': style_rule(state.get('style')), 'source_briefs': source_briefs})
        if not isinstance(plan.get('outline'), list) or not plan['outline']:
            raise ValueError('策划大纲无效')
        roles = plan.get('roles')
        plan['roles'] = [item for item in roles if isinstance(item, dict) and item.get('speaker') in state['speakers']] if isinstance(roles, list) else []
        plan['speakers'] = state['speakers']
        state['plan'] = plan
        await save_checkpoint('planned', state)
        return state

    async def researcher(state):
        if state.get('checkpoint_stage') in ('researched', 'drafted', 'reviewed', 'complete'):
            return state
        await on_step("研究：搜索资料并初筛、精筛证据")
        sources = list(state['sources'])
        async def add_search_results(query, *, fetch_pages=False):
            found = await asyncio.wait_for(search_tool.run_json({'query': query}, CancellationToken()), timeout=45)
            next_id = max([int(s['source_id']) for s in sources] or [0]) + 1
            known_urls = {x['url'] for x in sources}
            fetcher = MaterialSearcherService() if fetch_pages else None
            choices = found[:5] if fetch_pages else found
            pages = await asyncio.gather(*(fetcher.fetch_content(item['url']) if item.get('url') else asyncio.sleep(0, result=(None, None))
                                           for item in choices)) if fetcher else [(None, None)] * len(choices)
            for item, (page, _) in zip(choices, pages):
                url = item.get('url') or ''
                if not url.startswith(('https://', 'http://')) or url in known_urls or not item.get('content'):
                    continue
                excerpt = page[:12000] if page else item['content'][:1000]
                sources.append({'source_id': next_id, 'title': item.get('title') or '搜索结果', 'url': url,
                                'source_type': 'search_result', 'basis': 'page' if page else 'search_snippet',
                                'summary': item['content'][:2000], 'excerpt': excerpt, 'points': []})
                known_urls.add(url)
                next_id += 1
        try:
            query = (f'"{state["book"]["title"]}" {state["theme"]} 名场面 标志台词 人物解读 争议评价'
                     if state.get('format') == 'douyin' else
                     f'"{state["book"]["title"]}" {state["book"].get("author") or ""} {state["theme"]} book review')
            await add_search_results(query)
        except Exception as error:
            logger.warning('event=research_search_failed book=%s theme=%s error=%s', state.get('book'), state.get('theme'), type(error).__name__, exc_info=True)
            state.setdefault('warnings', []).append('补充搜索失败，使用已有研究资料。')
        selected, evidence, warnings = await curate_review_sources(client, state['book'], sources)
        if not selected:
            raise ValueError('没有找到与目标作品相符的可用资料')
        gaps = evidence.get('gaps', []) if isinstance(evidence, dict) else []
        if gaps:
            await on_step("研究：针对资料缺口补充检索")
            book_query = f'"{state["book"]["title"]}" {state["book"].get("author") or ""}'
            topic = state['theme'] if state['theme'] != state['book']['title'] else ''
            queries = []
            if any(re.search(r'专业|评论|学术|理论|研究|证据', gap) for gap in gaps):
                queries.append(f'{book_query} professional book review scholarly critique')
            if any(re.search(r'情节|故事|内容|原文|章节|经历', gap) for gap in gaps):
                queries.append(f'{book_query} detailed plot summary chapter analysis')
            if any(re.search(r'生平|作者|背景', gap) for gap in gaps):
                queries.append(f'{state["book"].get("author") or ""} biography writing background {state["book"]["title"]}')
            if topic:
                queries.append(f'{book_query} {topic} thematic analysis')
            added = 0
            for query in queries[:4]:
                try:
                    before = len(sources)
                    await add_search_results(query, fetch_pages=True)
                    added += len(sources) - before
                except Exception as error:
                    logger.warning('event=gap_search_failed book=%s error=%s', state.get('book'), type(error).__name__, exc_info=True)
            if added:
                try:
                    refreshed, refreshed_evidence, refreshed_warnings = await curate_review_sources(client, state['book'], sources)
                    if refreshed:
                        selected, evidence = refreshed, refreshed_evidence
                    warnings.extend(refreshed_warnings)
                except Exception as error:
                    logger.warning('event=gap_screening_failed book=%s error=%s', state.get('book'), type(error).__name__, exc_info=True)
                    warnings.append('补充资料未能完成筛选，请人工核对。')
        state['sources'] = selected
        state['evidence'] = evidence
        state.setdefault('warnings', []).extend(warnings)
        state['screening_incomplete'] = bool(warnings)
        await save_checkpoint('researched', state)
        return state

    async def writer(state):
        if state.get('decision') in ('approved', 'stop') or len(state.get('drafts', [])) > len(state.get('reviews', [])):
            return state
        iteration = len(state.get('drafts', [])) + 1
        if state.get('manual_revision_target') and iteration != state['manual_revision_target']:
            return state
        await on_step(f"撰稿：生成第 {iteration} 版{len(state['speakers'])}人文稿")
        role_rule = ('这是单人节目，只写“主持人：”独白，不要生成嘉宾或问答。' if len(state['speakers']) == 1
                     else f"这是{len(state['speakers'])}人节目，每位角色都要有实质台词。")
        language_rule = ('台词正文全部使用自然中文。' if state['language'] == 'zh' else
                         'Write all spoken dialogue in natural English. Keep the Chinese speaker labels exactly as provided in speakers (e.g. 主持人：), and keep citations in [source_id] form; book titles and proper nouns may remain in their original language. Do not translate the speaker labels.')
        prompt = _writer_prompt(role_rule, language_rule, douyin=state.get('format') == 'douyin')
        base_payload = {**{k: state.get(k) for k in ('book', 'theme', 'duration', 'audience', 'speakers', 'language', 'plan')}, 'style': style_rule(state.get('style')),
                        'sources': prepare_writer_sources(state.get('sources')),
                        'evidence': state.get('evidence'), 'feedback': state.get('feedback')}
        previous_script = state['drafts'][-1]['content'] if state.get('drafts') else None
        if previous_script:
            if len(previous_script) > MAX_PREVIOUS_SCRIPT_CHARS:
                previous_script = previous_script[:MAX_PREVIOUS_SCRIPT_CHARS] + '\n……（前稿过长，已截断）'
        base_payload['previous_script'] = previous_script

        async def complete(payload, max_tokens):
            # 空正文多为推理模型思考耗尽 max_tokens 或偶发空响应：
            # 逐次放大预算重试，而不是让整段（乃至整个任务）直接失败。
            budget = max_tokens
            for attempt in range(3):
                content = await asyncio.wait_for(writer_client.chat_completion([
                    {'role': 'system', 'content': prompt + UNTRUSTED_NOTICE},
                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
                ], temperature=0.7, max_tokens=budget), timeout=180)
                if isinstance(content, str) and content.strip():
                    return content.strip()
                logger.warning('Podcast writer returned empty content (attempt %d, max_tokens=%d)',
                               attempt + 1, budget)
                budget = min(budget * 2, 12000)
            raise ValueError('播客脚本为空')

        plan = state.get('plan') if isinstance(state.get('plan'), dict) else {}
        outline = plan.get('outline') if isinstance(plan.get('outline'), list) else []
        sections = [item for item in outline if isinstance(item, dict)]
        if len(sections) <= 1 or state.get('format') == 'douyin':
            # 抖音稿整篇一次写完：分段生成会产生论文式过渡、设问堆积、气口断裂，
            # 2 分钟稿不需要分段，一气呵成才有命运推进感。
            content = await complete(base_payload, 6000)
        else:
            try:
                duration = float(state.get('duration') or 1)
            except (TypeError, ValueError):
                duration = 1.0
            fallback_minutes = max(duration / len(sections), 0.5)
            # 抖音模式：大纲各段分钟数常虚报总和超目标，按比例压缩到目标时长，
            # 否则每段按虚报分钟写，成稿必然超时（林冲实测 3.5 分钟）。
            if state.get('format') == 'douyin':
                raw = [_section_minutes(s, fallback_minutes) for s in sections]
                total_raw = sum(raw) or duration
                scale = duration / total_raw if total_raw > duration else 1.0
                section_minutes = [max(m * scale, 0.3) for m in raw]
            else:
                section_minutes = None
            parts = []
            for index, section in enumerate(sections):
                title = str(section.get('title') or f'第 {index + 1} 段')
                focus = str(section.get('focus') or '')
                minutes = section_minutes[index] if section_minutes else _section_minutes(section, fallback_minutes)
                previous_tail = parts[-1][-500:] if parts else ''
                budget_chars = int(minutes * (240 if state['language'] == 'zh' else 150))
                instruction = (f'只写第 {index + 1}/{len(sections)} 段「{title}」，目标约 {minutes:g} 分钟'
                               f'（台词正文约 {budget_chars} 字，上下浮动不超过 20%，宁短勿长），重点：{focus or "围绕大纲展开"}。'
                               '不要写其他段落，不要重复上一段。')
                if state.get('format') == 'douyin':
                    instruction += ('这是开场段，第一句就是结局钩子、命运反差或环境定调，不介绍书。'
                                    if index == 0 else '承接上一段结尾自然进入本段，每句推进命运。')
                    instruction += f'本段正文硬上限{budget_chars}字，写超就删解释句；单人独白，不要追问、不要对话交锋、不要解释过渡；大纲 focus 点名的名场面锚点本段必须写到。'
                else:
                    instruction += ('这是开场段，必须在开头 30 秒内给出问题、反常识观点或具体场景作为钩子。'
                                    if index == 0 else '承接上一段结尾自然进入本段。')
                    instruction += '本段至少安排一次追问或观点交锋。'
                payload = {**base_payload,
                           'section': {'index': index + 1, 'total': len(sections), 'title': title,
                                       'focus': focus, 'minutes': minutes},
                           'section_instruction': instruction, 'previous_tail': previous_tail}
                try:
                    parts.append(await complete(payload, _segment_max_tokens(minutes, state['language'])))
                except Exception as error:
                    # 分段失败不应拖垮整任务：瘦身 payload（证据截短、去掉前稿）再试一次。
                    logger.warning('Podcast segment %d failed (%s), retrying with slim payload',
                                   index + 1, type(error).__name__)
                    slim = {**payload, 'previous_script': None,
                            'sources': [{**s, 'excerpt': (s.get('excerpt') or '')[:1500]}
                                        for s in payload.get('sources') or []]}
                    parts.append(await complete(slim, _segment_max_tokens(minutes, state['language'])))
            content = '\n\n'.join(parts)
        cleaned = normalize_citations(content.strip())
        if state.get('format') == 'douyin':
            # 抖音口播稿不带引用编号：念出来出戏，发布包也不需要
            cleaned = re.sub(r'\[\d+\]', '', cleaned)
            # 元叙述整句删除，不触发改稿循环（改稿循环本身磨平文学性）
            cleaned = re.sub(r'[^。！？\n]*(?:读者评论|情节概述|版本而异|这是解读|原著没明写|未在现有资料|这是读者)[^。！？\n]*[。！？]', '', cleaned)
        state.setdefault('drafts', []).append({'iteration': iteration, 'content': cleaned})
        await save_checkpoint('drafted', state)
        return state

    async def critic(state):
        if state.get('decision') in ('approved', 'stop') or len(state.get('reviews', [])) >= len(state.get('drafts', [])):
            return state
        iteration = len(state['drafts'])
        await on_step(f"评审：检查第 {iteration} 版事实、口语化与节奏")
        draft = state['drafts'][-1]['content']
        known = {str(s['source_id']) for s in state['sources']}
        cited = re.findall(r'\[(\d+)\]', draft)
        mechanical = []
        try:
            turns = script_segments(draft, state['speakers'])
            spoken = ' '.join(text for _, text in turns)
            han = sum('\u3400' <= char <= '\u9fff' for char in spoken)
            english = len(re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", spoken))
            if state['language'] == 'en' and han > max(20, english // 3):
                mechanical.append('所选英文文稿含有过多中文台词，请改为英文；角色标签可以保留中文。')
            if state['language'] == 'zh' and english > max(40, han):
                mechanical.append('所选中文文稿含有过多英文台词，请改为中文；书名和专有名词可以保留原文。')
        except ValueError as error:
            mechanical.append(str(error))
        if any(i not in known for i in cited) or (not cited and state.get('format') != 'douyin'):
            # 抖音模式引用可选：冷门人物来源常未覆盖，强挂引用反而虚假引用。
            mechanical.append('缺少有效引用，或引用了不存在的来源。')
        if re.search(r'忠实读者|我读过|我读完|我看过这本|我的亲身体验|亲自读过', draft):
            mechanical.append('角色可能虚构了个人身份或阅读经历。')
        if state.get('format') == 'douyin' and re.search(r'有人说|有人赞|有人骂|读者说|有读者', draft):
            mechanical.append('抖音稿禁止"有人说/读者说"元叙述，观点直接断言。')
        if state.get('format') == 'douyin':
            sentences = [s.strip() for s in re.split(r'[。！？]', draft) if len(s.strip()) >= 12]
            dupes = {s for s in sentences if sentences.count(s) > 1}
            if dupes:
                mechanical.append(f'重复句复读：{"；".join(list(dupes)[:2])}，删去一处换新意象。')
        duration = estimated_minutes(draft)
        floor = 0.8 if state.get('format') == 'douyin' else 0.65
        if duration < state['duration'] * floor:
            mechanical.append(f'预计口播约 {duration} 分钟，低于目标 {state["duration"]} 分钟。')
        ceiling = 1.15 if state.get('format') == 'douyin' else 1.4
        if duration > state['duration'] * ceiling:
            mechanical.append(f'预计口播约 {duration} 分钟，明显超过目标 {state["duration"]} 分钟，必须删到520字内：砍解释句和第二判断，只留命运推进。')
        if state.get('screening_incomplete'):
            mechanical.append('资料筛选存在未解决的问题，请人工核实。')
        douyin_critic = ('【抖音爆款评审】文学感优先于事实洁癖：评审的首要任务是判断这稿子能不能让人停下来、看完、点赞，'
                         '不是逐句查来源。第一句是否命运反差/结局钩子/环境定调，每句是否推进命运，'
                         '是否有重新定义式金句、观众代入句、具体物件细节，结尾是否留白——这些决定通过与否。'
                         '名著广为人知的情节视为常识；氛围细节、合理想象的场景、人物心理揣测都是文学手法，不判失败；'
                         '观点鲜明甚至偏激是优点，不要要求"有读者认为"式 hedging，那会杀死文学感。'
                         '只有编造关键情节、张冠李戴、明显事实错误、漏写证据中的标志性名场面才判不通过；'
                         '稿子已能发布时 approved 给 true，issues 里照样可以留文学润色建议——建议不是否决。不要给删细节、加标注的建议。'
                         if state.get('format') == 'douyin' else '')
        if state.get('format') == 'douyin':
            prompt = ('你是抖音爆款评审。' + douyin_critic
                      + 'issues 最多 3 条，只写真正伤爆款的问题；小瑕疵不要提，提了 writer 改稿只会越改越平。'
                      '改稿方向永远是更狠、更具体、更文学，不是更谨慎、更标注、更 hedging。')
        else:
            prompt = ('你是播客稿评审，严格检查台词正文是否符合 language 指定语言（角色标签始终使用 speakers 中的中文标签）、逐句事实是否被来源支持、观点是否错误归属、是否虚构角色的身份与阅读经历、'
                      + '台词是否严格使用指定角色，以及'
                      '用语是否自然、逻辑与节奏是否流畅。自然口语是播客优点，不要把自然口语化当作缺点。'
                      '没有原文或专业评论时要明确，不得给未证实内容放行；如果稿件已准确说明资料缺口，不要仅因缺少资料自动判失败。')
        prompt += ('另请从吸引力维度各打 1-5 分：hook（开头 30 秒钩子）、specificity（具体细节）、dynamics（对话交锋）、pacing（节奏）。'
                  '任一维度 <=2 分时必须判不通过，并在 issues 中给出可执行的具体修改建议。'
                  '只有没有实质问题才批准。只输出JSON：{"approved":false,"issues":["具体问题和修改建议"],"summary":"评审说明","scores":{"hook":3,"specificity":3,"dynamics":3,"pacing":3}}。')
        scores = {}
        try:
            review = await _json_completion(client, prompt, {'book': state['book'], 'speakers': state['speakers'], 'language': state['language'], 'plan': state['plan'], 'sources': state['sources'], 'evidence': state['evidence'], 'script': draft, 'estimated_minutes': duration}, max_tokens=1600, thinking='off')
            if not isinstance(review.get('approved'), bool) or not isinstance(review.get('issues'), list):
                raise ValueError('Invalid critic result')
            issues = [str(x).strip() for x in review['issues'] if isinstance(x, str) and x.strip()]
            if not review['approved'] and not issues:
                issues.append('评审未提供明确的修改意见，请人工核查。')
            raw_scores = review.get('scores')
            if isinstance(raw_scores, dict):
                for dimension in ('hook', 'specificity', 'dynamics', 'pacing'):
                    value = raw_scores.get(dimension)
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 5:
                        scores[dimension] = value
            low_scores = [dimension for dimension in ('hook', 'specificity', 'dynamics', 'pacing')
                          if dimension in scores and scores[dimension] <= 2]
            if low_scores:
                hints = {'hook': '在开头 30 秒加入问题、反常识观点或具体场景',
                         'specificity': '用场景、引文或数字替换抽象评价',
                         'dynamics': '增加追问、打断或观点交锋',
                         'pacing': '删减重复摘要，调整段落长短和停顿'}
                issues.append('吸引力维度偏低，需要具体修改：' + '；'.join(
                    f'{dimension} {scores[dimension]:g} 分，{hints[dimension]}' for dimension in low_scores))
            if re.search(r'未在现有资料|未核对|资料中未|\[\d+\]\[\d+\]', draft):
                mechanical.append('稿件混入编辑备注/未核对标注，必须删除，只留口播正文。')
            if state.get('format') == 'douyin' and draft.count('？') + draft.count('?') > 2:
                mechanical.append('设问太多：全篇问号最多 2 个，观点用断言推进，问题只留结尾引战一个。')
            if state.get('format') == 'douyin' and re.search(r'上一段|这一段|上一节|接下来我们|有人会说|有评论|两种读法', draft):
                mechanical.append('禁止论文式过渡与 hedging（上一段/有人会说/有评论/两种读法），直接断言推进命运。')
            approved = review['approved'] and not issues and not mechanical
            if state.get('format') == 'douyin' and not mechanical and not low_scores:
                # 抖音模式 issues 是文学润色建议而非否决理由：分数达标且无硬伤
                # （编造/张冠李戴/漏名场面）就通过，避免好稿被建议卡住白跑三稿。
                blocking = any(re.search(r'编造|张冠李戴|事实错误', x) for x in issues)
                avg = sum(scores.get(d, 0) for d in ('hook', 'specificity', 'dynamics', 'pacing')) / 4
                if not blocking and scores.get('hook', 0) >= 3 and avg >= 3:
                    approved = True
            summary = str(review.get('summary', ''))[:2000]
        except Exception as error:
            logger.warning('event=critic_failed book=%s iteration=%s error=%s', state.get('book'), iteration, type(error).__name__, exc_info=True)
            approved, issues, summary, scores = False, ['评审未能完成，请人工核查。'], '评审未完成', {}
        issues = list(dict.fromkeys(mechanical + issues))
        feedback = {'iteration': iteration, 'approved': approved, 'issues': issues,
                    'summary': summary, 'estimated_minutes': duration, 'scores': scores}
        state.setdefault('reviews', []).append(feedback)
        state['feedback'] = feedback
        state['decision'] = 'approved' if approved else 'stop' if state.get('manual_revision_target') or iteration >= MAX_DRAFTS else 'revise'
        await save_checkpoint('reviewed', state)
        return state

    async def finalizer(state):
        await on_step('完成：整理脚本与评审结果')
        if state.get('format') == 'douyin' and state.get('drafts') and not state.get('publish_pack'):
            # 发布包：标题/简介/话题/置顶评论/封面大字，生成完直接能发。
            try:
                await on_step('抖音爆款：生成发布包（标题/简介/话题/置顶评论）')
                state['publish_pack'] = await _json_completion(
                    client,
                    '你是抖音运营。根据口播稿生成发布包：title 用人物标志台词或命运反差句（20字内）；'
                    'description 是简介文案，用命运反差句式复述人物一生（150字内）；'
                    'hashtags 5 个话题标签；pinned_comment 是置顶评论，用争议问题引战引共鸣；'
                    'cover_text 是封面大字（8字内，最狠的一句）；cover_prompt 是封面图生成提示词（竖屏9:16、人物剪影、命运场景、暗黑电影感，50字内，可直接粘贴到绘图工具）；next_episode 推荐下一期人物及一句话理由（合集连载）；'
                    'voice_notes 是配音情绪标注数组，每项{"line":"原句开头几字","note":"重读/停顿/压低/加速等"}，标钩子句和金句；'
                    'series_plan 是合集连载规划数组，接下来5期人物，每项{"theme":"人物传主题","hook":"一句话命运钩子"}，强意志/高争议人物优先，冷热搭配。只输出JSON：'
                    '{"title":"","description":"","hashtags":[],"pinned_comment":"","cover_text":"","cover_prompt":"","next_episode":"","voice_notes":[],"series_plan":[]}。',
                    {'book': state['book'], 'theme': state.get('theme'),
                     'script': state['drafts'][-1]['content']}, max_tokens=1200)
            except Exception as error:
                logger.warning('event=publish_pack_failed book=%s error=%s', state.get('book'), type(error).__name__, exc_info=True)
        await save_checkpoint('complete', state)
        return state

    planner_agent = ResearchAgent('PlannerAgent', '策划播客大纲', planner)
    researcher_agent = ResearchAgent('ResearcherAgent', '调用搜索工具并初筛、精筛资料', researcher)
    writer_agent = ResearchAgent('ScriptWriterAgent', '根据证据撰写指定人数的播客稿', writer)
    critic_agent = ResearchAgent('CriticAgent', '检查事实、口语化、节奏和时长', critic)
    final_agent = ResearchAgent('FinalizerAgent', '整理最终文稿和评审', finalizer)
    participants = [planner_agent, researcher_agent, writer_agent, critic_agent, final_agent]
    graph = DiGraphBuilder().add_node(planner_agent).add_node(researcher_agent).add_node(writer_agent, activation='any').add_node(critic_agent).add_node(final_agent)
    graph.add_edge(planner_agent, researcher_agent).add_edge(researcher_agent, writer_agent).add_edge(writer_agent, critic_agent)
    graph.add_edge(critic_agent, writer_agent, condition=lambda message: json.loads(message.content).get('decision') == 'revise', activation_group='revision')
    graph.add_edge(critic_agent, final_agent, condition=lambda message: json.loads(message.content).get('decision') in ('approved', 'stop'))
    runtime = SingleThreadedAgentRuntime()
    runtime.start()
    try:
        team = GraphFlow(participants=participants, graph=graph.build(), runtime=runtime, max_turns=12)
        result = await team.run(task=json.dumps(state, ensure_ascii=False))
        final = json.loads(result.messages[-1].content)
        if not final.get('reviews') or final.get('decision') not in ('approved', 'stop'):
            raise ValueError('播客评审流程未完成')
        return final
    finally:
        await runtime.stop_when_idle()
