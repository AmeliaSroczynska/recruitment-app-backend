# Aplikacja webowa do zarządzania procesami rekrutacyjnymi i wdrożeniowymi w organizacjach studenckich - backend

Frontend jest w osobnym repozytorium: [recruitment-app-frontend](https://github.com/AmeliaSroczynska/recruitment-app-frontend).

## Gdzie działa

- Dokumentacja API (Swagger): https://rekrutownik-backend.vercel.app/api/docs/
- Aplikacja dla użytkowników: https://rekrutownik.vercel.app

Backend działa na Vercelu, baza PostgreSQL na Neonie, a pliki w Supabase Storage.

## Technologie

Python 3.12, Django 5.2, Django REST Framework, PostgreSQL, drf-spectacular (Swagger), pytest, Ruff, GitHub Actions.

## Co jest w projekcie

- `config/` - ustawienia Django, główne adresy URL, obsługa plików
- `accounts/` - konta i logowanie kodem wysyłanym na e-mail
- `organizations/` - organizacje, edycje naboru, członkowie i ich role
- `recruitment/` - formularz zgłoszeniowy, zgłoszenia, oceny, notatki, rozmowy, statystyki i analiza AI
- `onboarding/` - wdrożenie przyjętych osób (zadania, mentorzy, baza wiedzy)
- `*/tests/` - testy każdej aplikacji
- `.github/workflows/` - CI (lint, formatowanie, migracje, testy) i codzienne usuwanie danych starszych niż 2 lata

## Jak uruchomić lokalnie

Potrzebny jest Python 3.12 i działający PostgreSQL.

1. Utwórz bazę danych, np. `createdb recruitment_app`.
2. Utwórz środowisko i zainstaluj zależności:

   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Skopiuj `.env.example` do `.env` i uzupełnij przynajmniej `DJANGO_SECRET_KEY` oraz dane bazy (`DB_*`). Bez ustawień poczty kody logowania wypisują się w terminalu. Bez danych Supabase Storage pliki zapisują się lokalnie w `media/`, a bez `GEMINI_API_KEY` nie działa analiza AI.
4. Uruchom migracje i serwer:

   ```bash
   python manage.py migrate
   python manage.py createcachetable
   python manage.py runserver
   ```

API działa pod http://localhost:8000/api/, a Swagger pod http://localhost:8000/api/docs/.

## Testy i sprawdzanie kodu

```bash
pytest --cov
ruff check .
ruff format --check .
```
