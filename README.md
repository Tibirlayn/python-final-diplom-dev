# Дипломный проект профессии «Python-разработчик: расширенный курс»

## Backend-приложение для автоматизации закупок

### Локальный запуск

Требуется Python 3.10 или новее. Выполните команды в папке с `manage.py`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

В Linux и macOS создайте окружение командой `python3 -m venv .venv` и активируйте его через `source .venv/bin/activate`.

Для проверки откройте [GET /api/v1/health](http://127.0.0.1:8000/api/v1/health).
Ожидаемый ответ — `{"status":"ok"}`. Запрос доступен без авторизации.

Для запуска тестов выполните `python manage.py test backend` в активированном окружении.
Локальная база SQLite создаётся в файле `development.sqlite3`.

### Импорт товаров из YAML

Проверка структуры и значений без записи в базу данных:

```bash
python manage.py import_shop data/shop1.yaml --dry-run
```
