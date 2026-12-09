"""Run component tests against an ephemeral standard Evennia host, never a game save."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parents[1]
for component in sorted((ROOT / 'components').iterdir()):
    if (component / 'pyproject.toml').exists():
        sys.path.insert(0, str(component))
import evennia

@contextmanager
def isolated_host():
    work = ROOT / '.test-work'
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='host-', dir=work) as folder:
        host = Path(folder)
        template = Path(evennia.__file__).parent / 'game_template'
        shutil.copytree(template, host, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
        sys.path.insert(0, str(host))
        settings = host / 'server/conf/settings.py'
        settings.write_text(settings.read_text(encoding='utf-8').replace('{servername}', repr('Stack regression host')), encoding='utf-8')
        (host / 'server/conf/secret_settings.py').write_text('SECRET_KEY = "isolated-stack-regression-only"\n', encoding='utf-8')
        with settings.open('a', encoding='utf-8') as file:
            file.write('\nSECRET_KEY = "isolated-stack-regression-only"\n')
            file.write('INSTALLED_APPS += ["activity", "llmstore", "crawlerbrain", "llmagent", "agency", "cognition"]\n')
            file.write('PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]\n')
            file.write('ROOT_URLCONF = "stack_test_urls"\n')
            file.write('DEFAULT_AUTO_FIELD = "django.db.models.AutoField"\n')
            file.write('COGNITION_ENABLED = False\n')
        (host / 'stack_test_urls.py').write_text('urlpatterns = []\n', encoding='utf-8')
        os.environ['DJANGO_SETTINGS_MODULE'] = 'server.conf.settings'
        os.chdir(host)
        try:
            import django
            django.setup()
            evennia._init()
            yield host
        finally:
            os.chdir(ROOT)
            from django.db import connections
            connections.close_all()
            from evennia.utils import logger
            for handle in list(logger._LOG_FILE_HANDLES.values()):
                handle.close()
            logger._LOG_FILE_HANDLES.clear()
            import logging
            logging.shutdown()


def main():
    with isolated_host():
        from django.core.management import execute_from_command_line
        args = sys.argv[1:] or ['test', 'activity', 'llmstore', 'crawlerbrain', 'llmagent', 'agency', 'cognition', 'limbic', '--noinput']
        execute_from_command_line(['stack-tests', *args])

if __name__ == '__main__':
    main()
