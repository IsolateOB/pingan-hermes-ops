import asyncio
import contextlib
import hashlib
import importlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, '/home/ubuntu/.hermes/hermes-agent')
import hermes_bootstrap
import qrcode
from dotenv import dotenv_values
from gateway.status import profile_platforms_from_multiplexer, read_runtime_status
from hermes_cli.gateway_multiplex_served import notify_multiplexer_profiles_changed
from hermes_constants import get_default_hermes_root

os.umask(0o077)
hermes = '/home/ubuntu/.local/bin/hermes'
config = {
    'model.default': 'deepseek-flash',
    'model.provider': 'deepseek',
    'terminal.cwd': '/home/ubuntu/knowledge/pingan',
    'terminal.backend': 'local',
    'platforms.weixin.enabled': 'true',
    'security.allow_lazy_installs': 'false',
    'curator.enabled': 'false',
}
PROFILE_ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
RESERVED_PROFILE_NAMES = {'default', 'root', 'admin', 'system', 'hermes', 'config', 'profiles'}

work: Path | None = None
current: Path | None = None
root: Path = get_default_hermes_root()
qr: Path | None = None
progress: Path | None = None
claim: Path | None = None
adapter = None
requested_profile: str | None = None
owner_name: str = ''


class Expired(Exception):
    pass


class Existing(Exception):
    pass


class Blocked(Exception):
    pass


def parse_cli_arg(flag: str, env_key: str) -> str:
    if flag in sys.argv:
        idx = sys.argv.index(flag)
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1].strip()
    return os.environ.get(env_key, '').strip()


def normalize_profile_name(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r'[\s]+', '_', raw.strip().lower()).strip('_-')
    if not s or len(s) > 64:
        return None
    if not PROFILE_ID_RE.fullmatch(s):
        return None
    if s in RESERVED_PROFILE_NAMES:
        return None
    return s


def pick_profile_name(bot: str, requested: str | None, profiles_dir: Path) -> str:
    base = normalize_profile_name(requested)
    if not base:
        return 'wechat-' + bot.split('@')[0].lower()
    if not (profiles_dir / base).exists():
        return base
    for i in range(2, 51):
        suffix = f'_{i}'
        cand = base[: 64 - len(suffix)] + suffix
        if not (profiles_dir / cand).exists():
            return cand
    bot_suffix = '_' + bot.split('@')[0].lower()[:6]
    return base[: 64 - len(bot_suffix)] + bot_suffix


def resolve_work_dir() -> Path:
    raw = None
    if '--work-dir' in sys.argv:
        idx = sys.argv.index('--work-dir')
        if idx + 1 >= len(sys.argv) or not sys.argv[idx + 1].strip():
            print('微信连接流程未完成，阻塞步骤：isolated_work_dir_required', flush=True)
            sys.exit(1)
        raw = sys.argv[idx + 1]
    elif os.environ.get('WEIXIN_CONNECT_WORK_DIR', '').strip():
        raw = os.environ['WEIXIN_CONNECT_WORK_DIR'].strip()
    candidate = Path(raw).resolve() if raw else Path(__file__).resolve().parent
    scripts_dir = Path('/home/ubuntu/.hermes/scripts').resolve()
    if candidate == scripts_dir or not candidate.is_dir():
        print('微信连接流程未完成，阻塞步骤：isolated_work_dir_required', flush=True)
        sys.exit(1)
    return candidate


def load_weixin_adapter(current_home: Path, root_home: Path):
    try:
        from plugins.platforms.weixin import adapter as core_adapter
        return core_adapter
    except ModuleNotFoundError:
        pass
    for plugins_dir in (current_home / 'plugins', root_home / 'plugins'):
        if (plugins_dir / 'weixin' / 'adapter.py').is_file():
            pstr = str(plugins_dir)
            if pstr not in sys.path:
                sys.path.insert(0, pstr)
            return importlib.import_module('weixin.adapter')
    raise Blocked('weixin_plugin_missing')


def ensure_weixin_plugin(target_home: Path, current_home: Path, root_home: Path) -> None:
    dest_plugins = target_home / 'plugins'
    dest_wx = dest_plugins / 'weixin'
    if not (dest_wx / 'adapter.py').is_file():
        src_plugins = next(
            (cand for cand in (root_home / 'plugins', current_home / 'plugins') if (cand / 'weixin' / 'adapter.py').is_file()),
            None,
        )
        if src_plugins is None:
            raise Blocked('weixin_plugin_missing')
        dest_plugins.mkdir(exist_ok=True)
        if dest_wx.is_symlink() or dest_wx.is_file():
            dest_wx.unlink()
        elif dest_wx.exists():
            shutil.rmtree(dest_wx)
        shutil.copytree(src_plugins / 'weixin', dest_wx)
        src_meta_path = src_plugins / '.install-metadata.json'
        if src_meta_path.is_file():
            src_meta = json.loads(src_meta_path.read_text(encoding='utf-8'))
            if 'weixin' in src_meta:
                dest_meta_path = dest_plugins / '.install-metadata.json'
                dest_meta = json.loads(dest_meta_path.read_text(encoding='utf-8')) if dest_meta_path.is_file() else {}
                dest_meta['weixin'] = src_meta['weixin']
                secret_json(dest_meta_path, dest_meta)
    cli(target_home.name, 'plugins', 'enable', 'weixin')


def ensure_pingan_file_router_plugin(target_home: Path, root_home: Path) -> None:
    src = root_home / 'plugins' / 'pingan-file-router'
    if not (src / 'plugin.yaml').is_file():
        return
    dest_plugins = target_home / 'plugins'
    dest_plugins.mkdir(exist_ok=True)
    dest = dest_plugins / 'pingan-file-router'
    if not dest.exists() and not dest.is_symlink():
        dest.symlink_to(src, target_is_directory=True)
    cli(target_home.name, 'plugins', 'enable', 'pingan-file-router')


def secret_json(path: Path, value: dict):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    tmp.chmod(0o600)
    tmp.replace(path)


def set_state(state: str, **details):
    assert progress is not None
    secret_json(progress, {'state': state, 'pid': os.getpid(), 'time': time.time(), **details})


def snapshot():
    assert current is not None
    return {name: hashlib.sha256((current / name).read_bytes()).hexdigest() for name in ('config.yaml', '.env')}


def png_once(token, url, *, report_render_error):
    assert qr is not None and work is not None
    if qr.exists():
        raise Expired
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or not (parsed.hostname == 'weixin.qq.com' or parsed.hostname.endswith('.weixin.qq.com')):
        raise Blocked('unexpected_qr_url')
    image = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=12, border=4)
    image.add_data(url)
    image.make(fit=True)
    temp = work / '.qr.png'
    image.make_image(fill_color='black', back_color='white').save(temp)
    temp.chmod(0o600)
    temp.replace(qr)
    extra = {}
    if requested_profile:
        extra['requested_profile'] = requested_profile
    if owner_name:
        extra['owner_name'] = owner_name
    set_state('waiting', **extra)


def cli(name, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('WEIXIN_')}
    # Prevent `profile create` / `plugins enable` from spawning background GitHub clones
    # of hermes-official-plugins (which exceed timeout and race with local weixin plugin install).
    env['HERMES_DISABLE_LAZY_INSTALLS'] = '1'
    done = subprocess.run([hermes, '-p', name, *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise Blocked('cli_' + '_'.join(args[:2]))
    return done.stdout.strip()


def clean_pending(account):
    assert work is not None and claim is not None and qr is not None
    (work / 'weixin' / 'accounts' / f'{account}.json').unlink(missing_ok=True)
    claim.unlink(missing_ok=True)
    qr.unlink(missing_ok=True)


def validate_identity(c):
    bot, user, token, endpoint = (c.get(k, '') for k in ('account_id', 'user_id', 'token', 'base_url'))
    if not re.fullmatch(r'[A-Za-z0-9_-]{3,80}@im\.bot', bot) or not re.fullmatch(r'[A-Za-z0-9_-]{3,120}@im\.wechat', user):
        raise Blocked('unexpected_account_id')
    url = urlsplit(endpoint)
    if url.scheme != 'https' or not url.hostname or not url.hostname.endswith('.weixin.qq.com'):
        raise Blocked('unexpected_base_url')
    if not token or any(ch in token for ch in '\r\n\x00'):
        raise Blocked('invalid_token')
    return bot, user


def install(creds, before):
    assert work is not None and current is not None and claim is not None and adapter is not None
    bot, user = validate_identity(creds)
    active_account = dotenv_values(current / '.env').get('WEIXIN_ACCOUNT_ID', '')
    if (
        bot == active_account
        or (root / 'weixin' / 'accounts' / f'{bot}.json').exists()
        or any((p / 'weixin' / 'accounts' / f'{bot}.json').exists() for p in (root / 'profiles').iterdir() if p.is_dir() and not p.name.startswith('.'))
    ):
        clean_pending(bot)
        raise Existing
    if active_account and re.fullmatch(r'[A-Za-z0-9_-]+@im\.bot', active_account):
        own = adapter.load_weixin_account(str(current), active_account) or {}
        if own.get('user_id') == user:
            clean_pending(bot)
            raise Existing

    name = pick_profile_name(bot, requested_profile, root / 'profiles')
    target = root / 'profiles' / name
    if target.exists():
        clean_pending(bot)
        raise Existing

    set_state('authorized', profile=name, owner_name=owner_name)
    secret_json(claim, {'profile': name, 'account_id': bot, 'owner_name': owner_name})
    cli(current.name, 'profile', 'create', name, '--no-alias', '--no-credentials', '--no-skills')
    if not target.is_dir() or target.is_symlink() or target.resolve() != target:
        raise Blocked('profile_path')
    (target / '.weixin-onboarding-owner').write_text(work.name, encoding='utf-8')
    for k, v in config.items():
        cli(name, 'config', 'set', k, v)
        if cli(name, 'config', 'get', k) != v:
            raise Blocked('config_readback')
    try:
        from ruamel.yaml import YAML
        _yaml = YAML()
        _yaml.preserve_quotes = True
        _rcfg = _yaml.load((root / 'config.yaml').read_text(encoding='utf-8')) or {}
        _fb = _rcfg.get('fallback_providers')
        _tcfg_path = target / 'config.yaml'
        _tcfg = _yaml.load(_tcfg_path.read_text(encoding='utf-8')) or {}
        if isinstance(_fb, list) and _fb:
            _tcfg['fallback_providers'] = _fb
        _skills_cfg = _tcfg.get('skills')
        if not isinstance(_skills_cfg, dict):
            _skills_cfg = {}
            _tcfg['skills'] = _skills_cfg
        _skills_cfg['creation_nudge_interval'] = 0
        with _tcfg_path.open('w', encoding='utf-8') as _f:
            _yaml.dump(_tcfg, _f)
    except Exception:
        pass
    soul = target / 'SOUL.md'
    soul.write_text('# 凤凰助手\n\n用中文，友善简洁。回答平安业务问题须遵守共享知识库 AGENTS.md。只使用本微信入口的私人会话及记忆。\n', encoding='utf-8')
    (target / 'skills').mkdir(exist_ok=True)
    for n in ('pingan-knowledge', 'pingan-life-benefit-curve', 'insurance-plan-infographic', 'weixin-add-account', 'nano-banana-ppt', 'lingbi-chat'):
        src = root / 'skills' / n
        dest = target / 'skills' / n
        if src.is_dir() and not dest.exists():
            dest.symlink_to(src, target_is_directory=True)
    env_path = target / '.env'
    if any(k.startswith('WEIXIN_') and v for k, v in dotenv_values(env_path).items()):
        raise Blocked('profile_already_configured')
    adapter.save_weixin_account(str(target), **creds)
    expected = {
        'WEIXIN_ACCOUNT_ID': bot,
        'WEIXIN_TOKEN': creds['token'],
        'WEIXIN_BASE_URL': creds['base_url'],
        'WEIXIN_DM_POLICY': 'allowlist',
        'WEIXIN_ALLOWED_USERS': user,
        'WEIXIN_ALLOW_ALL_USERS': 'false',
        'WEIXIN_GROUP_POLICY': 'disabled',
        'WEIXIN_HOME_CHANNEL': user,
    }
    root_env = dotenv_values(root / '.env', interpolate=False)
    for api_key_name in ('GEMINI_API_KEY', 'DEEPSEEK_API_KEY'):
        api_key_val = (root_env.get(api_key_name) or '').strip()
        if api_key_val:
            expected[api_key_name] = api_key_val
    temp = target / '.weixin-onboarding-env.tmp'
    initial = env_path.read_text(encoding='utf-8') if env_path.exists() else ''
    temp.write_text(initial.rstrip() + '\n' + '\n'.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in expected.items()) + '\n', encoding='utf-8')
    temp.chmod(0o600)
    temp.replace(env_path)
    read_env = dotenv_values(env_path, interpolate=False)
    read_record = adapter.load_weixin_account(str(target), bot)
    if any(read_env.get(k) != v for k, v in expected.items()) or not read_record or any(read_record.get(k) != creds[k] for k in ('token', 'base_url', 'user_id')):
        raise Blocked('credential_readback')
    ensure_weixin_plugin(target, current, root)
    try:
        ensure_pingan_file_router_plugin(target, root)
    except Exception:
        pass
    if owner_name:
        try:
            cli(current.name, 'profile', 'describe', name, '--text', f'{owner_name}（微信 {bot}）')
        except Exception:
            pass
    notify_multiplexer_profiles_changed(name)
    for _ in range(35):
        rec = read_runtime_status(root / 'gateway_state.json')
        status = profile_platforms_from_multiplexer(rec, name).get('weixin', {}).get('state')
        if status == 'connected':
            if snapshot() != before:
                raise Blocked('original_profile_changed')
            clean_pending(bot)
            (target / '.weixin-onboarding-owner').unlink(missing_ok=True)
            set_state('connected', profile=name, owner_name=owner_name, original_unchanged=True)
            if owner_name:
                print(f'已核验：新微信入口已连接（档案：{name}，姓名：{owner_name}），原入口配置未改动。', flush=True)
            else:
                print(f'已核验：新微信入口已连接（档案：{name}），原入口配置未改动。', flush=True)
            return
        time.sleep(1)
    raise Blocked('gateway_not_connected')


def init_runtime():
    global work, current, root, qr, progress, claim, adapter, requested_profile, owner_name
    work = resolve_work_dir()
    current = Path(os.environ['HERMES_HOME']).resolve()
    root = get_default_hermes_root()
    qr = work / '微信连接二维码.png'
    progress = work / 'progress.json'
    claim = work / 'claim.json'
    requested_profile = normalize_profile_name(parse_cli_arg('--profile-name', 'WEIXIN_CONNECT_PROFILE_NAME'))
    owner_name = parse_cli_arg('--owner-name', 'WEIXIN_CONNECT_OWNER_NAME')
    adapter = load_weixin_adapter(current, root)


if __name__ == '__main__':
    try:
        init_runtime()
        before = snapshot()
        adapter._print_qr = png_once
        logging.disable(logging.CRITICAL)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            creds = asyncio.run(adapter.qr_login(str(work), timeout_seconds=210))
        logging.disable(logging.NOTSET)
        if not creds:
            assert qr is not None
            if qr.exists():
                raise Expired
            raise Blocked('qrcode_fetch_failed')
        install(creds, before)
    except Expired:
        if qr is not None:
            qr.unlink(missing_ok=True)
        set_state('expired')
        print('微信连接二维码已过期，尚未新增绑定。', flush=True)
    except Existing:
        set_state('existing_account')
        print('扫码的是已有账号，未覆盖原连接。请用另一个微信。', flush=True)
    except Exception as e:
        stage = str(e) if isinstance(e, Blocked) else type(e).__name__
        set_state('blocked', step=stage)
        print('微信连接流程未完成，阻塞步骤：' + stage, flush=True)
        sys.exit(1)
