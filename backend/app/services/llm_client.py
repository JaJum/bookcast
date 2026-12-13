"""LLM client wrapper for OpenAI-compatible APIs."""

import asyncio
from openai import AsyncOpenAI
from pydantic import BaseModel, StrictBool, ValidationError
from typing import Literal
import logging
from typing import List, Dict, Any, Optional
from app.core.config import settings
from app.core.prompt_safety import UNTRUSTED_NOTICE, wrap_untrusted
from app.services.review_pipeline import parse_model_json
from app.services.usage import record_usage


logger = logging.getLogger(__name__)


class SourceClassification(BaseModel):
    source_type: Literal['professional_review', 'reader_review', 'publisher_description', 'author_interview', 'news_article', 'encyclopedia', 'other', 'irrelevant']
    reasoning: str
    is_about_target: StrictBool
    identity_reasoning: str
    summary: str
    key_points: List[str]


class LLMClient:
    """Wrapper for LLM API calls."""

    def __init__(self, role: str = ""):
        self.role = role
        # role='writer' 且配置了 WRITER_LLM_* 时单独走强模型，其余环节保持便宜模型。
        use_writer = role == 'writer' and bool(settings.WRITER_LLM_MODEL)
        api_key = settings.WRITER_LLM_API_KEY if use_writer and settings.WRITER_LLM_API_KEY else settings.LLM_API_KEY
        base_url = settings.WRITER_LLM_BASE_URL if use_writer and settings.WRITER_LLM_BASE_URL else settings.LLM_BASE_URL
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            # 推理模型单次生成常超过 60s，客户端超时必须大于外层 wait_for 的预算，
            # 否则长生成会被 httpx 提前掐断（表现为随机任务失败）。
            timeout=180,
            max_retries=1,
        )
        self.model = settings.WRITER_LLM_MODEL if use_writer else settings.LLM_MODEL
        self.max_tokens = settings.LLM_MAX_TOKENS
        self.temperature = settings.LLM_TEMPERATURE
        self._extra_body = None
        if not settings.LLM_ENABLE_THINKING and (
                'dashscope' in base_url or 'aliyuncs' in base_url
                or self.model.lower().startswith(('deepseek', 'qwen'))):
            self._extra_body = {'enable_thinking': False}

    async def chat_completion(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        thinking: str = 'off',
        json_mode: bool = False,
    ) -> str:
        """
        Send chat completion request.

        Args:
            messages: List of message dicts with 'role' and 'content'
            temperature: Override default temperature
            max_tokens: Override default max tokens

        Returns:
            Response content as string
        """
        # 推理模型的思考过程也消耗 max_tokens：预算太小时正文为空。
        # 在客户端层统一兜底——空正文时放大预算重试，所有调用方受益。
        budget = max_tokens if max_tokens is not None else self.max_tokens
        # DeepSeek Flash（百炼）专项适配：默认开思考且强度 high，思维链按输出计费
        # 并占用 max_tokens。按环节分档：写稿/筛选关思考保速度与创造力，
        # 策划/评审开 low 思考保判断质量。thinking_budget 对该模型无效，不传。
        extra = dict(self._extra_body or {})
        if thinking == 'off':
            extra['enable_thinking'] = False
        elif thinking in ('low', 'high', 'max'):
            extra['enable_thinking'] = True
            extra['reasoning_effort'] = thinking
            budget = max(budget, 4000)  # 给思维链留预算，防正文为空
        kwargs = {}
        if json_mode:
            # 该模型支持 JSON Object 结构化输出（不支持 JSON Schema）
            kwargs['response_format'] = {'type': 'json_object'}
        for attempt in range(3):
            response = await asyncio.wait_for(self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature if temperature is not None else self.temperature,
                max_tokens=budget,
                extra_body=extra or None,
                **kwargs,
            ), timeout=190)
            usage = getattr(response, 'usage', None)
            await record_usage('llm', model=self.model, role=self.role,
                               prompt_tokens=getattr(usage, 'prompt_tokens', 0) or 0,
                               completion_tokens=getattr(usage, 'completion_tokens', 0) or 0)
            content = response.choices[0].message.content if response.choices else None
            if isinstance(content, str) and content.strip():
                return content
            finish = response.choices[0].finish_reason if response.choices else 'no_choices'
            logger.warning('LLM returned empty content (attempt %d, max_tokens=%d, finish_reason=%s)',
                           attempt + 1, budget, finish)
            budget = min(budget * 2, 16000)
        return ''

    async def analyze_theme_match(
        self,
        book_title: str,
        book_author: Optional[str],
        book_description: Optional[str],
        theme: str,
        search_results: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Analyze if a book matches a theme based on available information.

        Returns dict with:
        - status: "candidate", "pending", or "no_evidence"
        - reasoning: explanation
        - evidence: list of supporting quotes
        - sources: list of source indices
        """
        author_info = f" by {book_author}" if book_author else ""
        desc_info = f"\n\nBook description: {book_description}" if book_description else ""

        search_context = "\n\n".join([
            f"Source {i+1} ({result.get('title', 'Untitled')}), URL: {result.get('url', '')}:\n{wrap_untrusted(result.get('content', ''), 500)}"
            for i, result in enumerate(search_results[:5])
        ])

        prompt = f"""Analyze whether the book "{book_title}"{author_info} relates to the theme: {theme}

{desc_info}

Available information from searches:
{search_context or "No search results available."}

Instructions:
1. Only judge based on actual evidence, not assumptions from the title
2. Distinguish between the target book and other works (series, adaptations, other books by same author)
3. Status should be:
   - "candidate": Clear evidence the book discusses this theme
   - "pending": Theme might be relevant but needs verification
   - "no_evidence": No evidence found for this theme

4. Provide specific reasoning and quote relevant passages
5. List which sources support your conclusion (zero-based indices)
6. Identify 1-3 alternative themes in Chinese that the supplied material actually describes, even when it does not support the requested theme. Only return an empty list if no alternative subject is supported by any supplied material.
7. Write the reasoning in Chinese and explain why the supplied material does or does not support the requested theme. Do not invent evidence or claim the book does not discuss a theme merely because the snippets do not mention it.

Respond in JSON format:
{{
  "status": "candidate|pending|no_evidence",
  "reasoning": "explanation here",
  "evidence": ["quote 1", "quote 2"],
  "source_indices": [0, 1],
  "suggested_themes": ["主题"]
}}"""

        messages = [
            {"role": "system", "content": "You are a literary research assistant analyzing book themes based on evidence. " + UNTRUSTED_NOTICE},
            {"role": "user", "content": prompt}
        ]

        response = await self.chat_completion(messages, temperature=0.3)

        # Parse JSON response
        try:
            result = parse_model_json(response)
            if not isinstance(result, dict):
                return {}
            if result.get('status') not in ('candidate', 'pending', 'no_evidence'):
                result['status'] = 'pending'
            indices = result.get('source_indices')
            result['source_indices'] = [i for i in indices if isinstance(i, int)
                                        and not isinstance(i, bool)
                                        and 0 <= i < len(search_results)] if isinstance(indices, list) else []
            return result
        except (ValueError, TypeError):
            # Fallback if LLM doesn't return valid JSON
            return {
                "status": "pending",
                "reasoning": f"Analysis incomplete: {response[:200]}",
                "evidence": [],
                "source_indices": []
            }

    async def classify_source(
        self,
        source_title: str,
        source_url: str,
        content: str,
        book_title: str,
        book_author: Optional[str],
    ) -> Dict[str, Any]:
        """
        Classify a source and verify it's about the target book.

        Returns dict with:
        - source_type: classification
        - reasoning: explanation
        - is_about_target: bool
        - identity_reasoning: explanation
        - summary: brief summary
        - key_points: list of key points
        """
        author_info = f" by {book_author}" if book_author else ""

        prompt = f"""Classify this source material and verify it discusses the target book.

Target book: "{book_title}"{author_info}

Source title: {source_title}
Source URL: {source_url}
Content (first 2000 chars):
{wrap_untrusted(content, 2000)}

Tasks:
1. Verify this source is about the TARGET BOOK, not:
   - Other books in the same series
   - Movie/TV adaptations
   - Other books by the same author
   - Books with similar titles

2. Classify the source type:
   - professional_review: A substantive review of the target book by a professional critic or review publication. A publisher site or news report alone is not a review.
   - reader_review: Independent reader review or blog
   - publisher_description: Publisher or bookstore description
   - author_interview: Interview with the author
   - news_article: News coverage
   - encyclopedia: Reference material
   - other: Other relevant content
   - irrelevant: Not about the target book or not useful

3. If the page is news, author interview, or a publisher description, use that type even when hosted on a review publication. If identity or review type is uncertain, use other and is_about_target=false.
4. Extract key information in Chinese; distinguish the available excerpt from full text.

Respond in JSON:
{{
  "source_type": "type from list above",
  "reasoning": "why this classification",
  "is_about_target": true/false,
  "identity_reasoning": "how you verified book identity",
  "summary": "2-3 sentence summary",
  "key_points": ["point 1", "point 2", "point 3"]
}}"""

        messages = [
            {"role": "system", "content": "You are a research librarian classifying source materials. " + UNTRUSTED_NOTICE},
            {"role": "user", "content": prompt}
        ]

        for attempt in range(2):
            response = await self.chat_completion(messages, temperature=0.2)
            try:
                result = parse_model_json(response)
                if isinstance(result, dict) and 'source_type' not in result and len(result) == 1:
                    result = next(iter(result.values()))
                return SourceClassification.model_validate(result).model_dump()
            except (ValueError, TypeError, ValidationError) as error:
                logger.warning('Source classification parse failed for %s (attempt %s): %s; response=%r',
                               source_url, attempt + 1, type(error).__name__, response[:500])
        raise ValueError(f'来源分类解析失败：{source_url}')

    async def assess_material_sufficiency(
        self,
        book_title: str,
        book_author: Optional[str],
        theme_matches: List[Dict[str, Any]],
        sources: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Assess whether collected materials are sufficient for a podcast episode.

        Returns dict with:
        - overall_assessment: "recommended", "insufficient", "needs_review", "no_theme_evidence"
        - reasoning: explanation
        - material_gaps: list of missing elements
        - suggested_searches: list of follow-up search suggestions
        """
        author_info = f" by {book_author}" if book_author else ""

        # Summarize theme matches
        theme_summary = "\n".join([
            f"- {tm['theme']}: {tm['status']} - {tm['reasoning'][:100]}"
            for tm in theme_matches
        ])

        # Count source types
        source_counts = {}
        for source in sources:
            st = source.get('source_type', 'other')
            source_counts[st] = source_counts.get(st, 0) + 1

        source_summary = "\n".join([
            f"- {st}: {count}" for st, count in source_counts.items()
        ])
        evidence_summary = "\n".join(
            f"- {s.get('title', '')}: {s.get('summary', '')[:400]}"
            for s in sources if s.get("title")
        )

        prompt = f"""Assess whether the collected materials are sufficient to produce a quality book podcast episode.

Book: "{book_title}"{author_info}

Theme Matches:
{theme_summary}

Source Breakdown:
{source_summary}
Total unique sources: {len(sources)}
Source descriptions (Gutenberg excerpts are partial text, not the full book):
{evidence_summary or 'No source descriptions available.'}

Requirements for a podcast episode:
1. Book identity must be clear
2. Need credible plot/content summary
3. Need at least some independent analysis (not just publisher descriptions)
4. Preferably multiple perspectives
5. If a theme was requested, its relevance must be supported by evidence; an empty Theme Matches section means this is a whole-book review with no theme filter

Assessment levels:
- "recommended": Sufficient diverse materials, and a good theme match only when a theme was requested
- "insufficient": Theme may match but materials too limited
- "needs_review": Uncertainty in book identity or theme evidence
- "no_theme_evidence": No theme evidence found

Respond in JSON:
{{
  "overall_assessment": "one of the four levels above",
  "reasoning": "detailed explanation referencing specific gaps or strengths",
  "material_gaps": ["gap 1", "gap 2"],
  "suggested_searches": ["search suggestion 1", "search suggestion 2"]
}}"""

        messages = [
            {"role": "system", "content": "You are a podcast production editor assessing research materials."},
            {"role": "user", "content": prompt}
        ]

        response = await self.chat_completion(messages, temperature=0.3)

        try:
            result = parse_model_json(response)
            return result
        except (ValueError, TypeError):
            return {
                "overall_assessment": "needs_review",
                "reasoning": "Assessment incomplete",
                "material_gaps": ["Unable to complete automated assessment"],
                "suggested_searches": []
            }
