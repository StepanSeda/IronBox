# IronBox Fitness – rezervační systém (maturitní práce)

Webová aplikace pro rezervaci lekcí. Python + Flask + SQLite.

## Spuštění
```
pip install -r requirements.txt
python app.py
```
Otevři http://127.0.0.1:5000. Databáze `ironbox.db` se vytvoří a naplní ukázkovými daty sama.
Admin: `admin@ironbox.cz` / `admin123` – při prvním přihlášení do administrace aplikace vynutí změnu hesla v profilu.
Ladicí režim: `set FLASK_DEBUG=1` (Windows) před `python app.py`. Na Windows lze také spustit `spust.bat`.

## Splnění zadání
| Požadavek | Kde |
|---|---|
| Nabídka lekcí a termínů | `/`, tabulky `classes`, `sessions` |
| Rezervace termínu | `POST /rezervovat/<id>` |
| Databáze | SQLite, 8 tabulek (`users`, `classes`, `sessions`, `bookings`, `waitlist`, `ratings`, `notifications`, `messages`) |
| Zpracování formulářů | registrace, přihlášení, admin, rezervace (validace na serveru) |
| Logika rezervací | kapacita, zákaz duplicit (UNIQUE), jen budoucí termíny, rušení |
| Uživatelé a role | hesla hashovaná, admin vs. klient |
| Zabezpečení | CSRF tokeny, hashovaná hesla, role, validace na serveru |
| Kontakt, profil, správa lekcí a uživatelů | `/kontakt`, `/profil`, `/admin` |

## Rozšíření
- Kredity: každá rezervace stojí 1 kredit, storno ho vrací, admin kredity přidává
- Čekací listina s automatickým přihlášením při uvolnění místa
- Týdenní opakování termínů v adminu, export prezenčky do CSV
- Hodnocení proběhlých lekcí (1–5 ⭐), průměr u lekcí a v adminu
- Notifikace v aplikaci (např. přihlášení z čekací listiny)
- Export vlastních rezervací do kalendáře (.ics)
- Statistiky v adminu: obsazenost, nejoblíbenější lekce

## Zabezpečení a spolehlivost
- Kontrola kapacity a vložení rezervace je jeden SQL příkaz (lekce se nepřeplní ani při souběžných požadavcích)
- `SECRET_KEY` z prostředí; lokálně se náhodný klíč uloží do `.secret_key` (není ve verzování)
- Přesměrování po akci jen na adresy vlastní aplikace
- Na Renderu (free plán) je souborový systém přechodný – databáze SQLite se při restartu vrací do výchozího stavu
