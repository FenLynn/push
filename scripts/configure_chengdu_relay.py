"""Export only Chengdu transport settings, not the full PUSH_ENV_FILE."""
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import dotenv_values
from core.chengdu_public import RELAY_BASE


def resolve_settings(dotenv_path, environ):
    values = dotenv_values(dotenv_path, interpolate=False) if Path(dotenv_path).is_file() else {}
    explicit = (environ.get('CHENGDU_RELAY_SECRET') or '').strip()
    embedded = (values.get('CHENGDU_RELAY_SECRET') or '').strip()
    secret = explicit or embedded
    if not secret:
        return {'CHENGDU_RELAY_BASE_URL': '', 'CHENGDU_RELAY_SECRET': ''}, 'unconfigured'
    if any(char in secret for char in '\r\n\0') or len(secret) > 4096:
        raise ValueError('Invalid Chengdu relay secret format; no value was logged')
    base = ((environ.get('CHENGDU_RELAY_BASE_URL') or '').strip()
            or (values.get('CHENGDU_RELAY_BASE_URL') or '').strip() or RELAY_BASE).rstrip('/')
    parsed = urlsplit(base)
    if (parsed.scheme != 'https' or parsed.hostname != 'derp.660415.xyz'
            or parsed.port != 63542 or parsed.path or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise ValueError('Chengdu relay must use the fixed HTTPS crawler endpoint')
    return {'CHENGDU_RELAY_BASE_URL': base, 'CHENGDU_RELAY_SECRET': secret}, (
        'separate Actions Secret' if explicit else 'PUSH_ENV_FILE')


def main():
    path = Path(__file__).resolve().parents[1] / '.env'
    settings, location = resolve_settings(path, os.environ)
    target = os.environ.get('GITHUB_ENV')
    if not target:
        raise RuntimeError('This preparation step requires the GitHub Actions environment file')
    secret = settings['CHENGDU_RELAY_SECRET']
    if secret:
        # Mask a value derived from a multiline Secret before exporting it.
        # GitHub consumes this workflow command; never echo the .env file.
        print('::add-mask::' + secret.replace('%', '%25'), flush=True)
    with open(target, 'a', encoding='utf-8') as output:
        for key, value in settings.items():
            output.write(f'{key}={value}\n')
    print('Chengdu relay configuration: ' + location + (
        '; authenticated VPS transport selected' if secret else '; original direct transport retained'))


if __name__ == '__main__':
    main()
