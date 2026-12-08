"""Prompt store: prompts/llm_prompts.yaml. Configuration errors fail loudly; nothing is hardcoded here."""

from functools import lru_cache
from pathlib import Path

import yaml

PROMPT_FILE = Path(__file__).resolve().parents[2] / 'prompts' / 'llm_prompts.yaml'


class PromptConfigurationError(ValueError):
    pass


@lru_cache(maxsize=4)
def load(path=str(PROMPT_FILE)):
    try:
        data = yaml.safe_load(Path(path).read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError) as e:
        raise PromptConfigurationError(f'Cannot read prompts from {path}: {e}') from e
    if not isinstance(data, dict) or 'version' not in data:
        raise PromptConfigurationError(f'{path} must be a mapping with a version key')
    return data


def get(task, part, path=str(PROMPT_FILE)):
    text = (load(path).get(task) or {}).get(part)
    if not isinstance(text, str) or not text.strip():
        raise PromptConfigurationError(f'Missing required prompt: {task}.{part}')
    return text


def version(path=str(PROMPT_FILE)):
    return str(load(path)['version'])
