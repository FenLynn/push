"""Prefer verified Chinese fields without replacing them with another language."""
import re


def is_chinese(value):
    text = str(value or '')
    return bool(re.search(r'[\u4e00-\u9fff]', text)) and not re.search(r'[\u3040-\u30ff\uac00-\ud7af]', text)


def prefer_chinese(current, incoming):
    return current if is_chinese(current) and not is_chinese(incoming) else incoming or current
