# Soft Robotic Actuator Control

## Funkcionalnosti

- **Motori 1 i 2:** Koordinisano kretanje za savijanje robotskog aktuatora u oba smera.
- **Motor 3:** Nezavisno upravljanje dodatnim mehanizmom.
- **Kontinuirano kretanje:** Motor 3 se kreće dok je odgovarajući taster pritisnut, a zaustavlja se nakon njegovog otpuštanja.

## Hardver

Sistem trenutno koristi tri koračna motora, svaki povezan sa TB6600 drajverom.

| Motor | STEP | DIR | ENA |
|---|---:|---:|---:|
| Motor 1 | 2 | 3 | 4 |
| Motor 2 | 5 | 6 | 7 |
| Motor 3 | 8 | 9 | 10 |

## Softver i instalacija

Za pokretanje sistema potrebno je instalirati Python i odgovarajuće biblioteke.

### Zavisnosti

```bash
pip install pyserial keyboard
```

### Pokretanje na Windows-u

1. Povezati Arduino ploču sa računarom.
2. Otvoriti terminal u direktorijumu projekta.
3. Pokrenuti Python skriptu:

```bash
py main.py
```

### Pokretanje na Linux-u

1. Povezati Arduino ploču sa računarom.
2. Instalirati biblioteke:

```bash
python3 -m pip install pyserial keyboard
```

3. Po potrebi dodati korisnika u grupu `dialout` radi pristupa serijskim portovima:

```bash
sudo usermod -aG dialout $USER
```

Nakon toga potrebno je odjaviti se i ponovo prijaviti.

4. Pokrenuti skriptu:

```bash
python3 main.py
```

**Napomena:** Biblioteka `keyboard` može imati ograničenja na Linux-u, naročito u Wayland okruženju. Ako detekcija tastera ne radi, potrebno je prilagoditi način očitavanja tastature.

## Upravljanje

Komande se zadaju pritiskanjem i držanjem odgovarajućih tastera.

| Taster | Funkcija |
|---|---|
| ← | Savijanje u jednom smeru |
| → | Savijanje u suprotnom smeru |
| G | Pokretanje trećeg motora u jednom smeru |
| H | Pokretanje trećeg motora u suprotnom smeru |
| Space | Zaustavljanje svih motora |
| Q | Izlazak iz Python aplikacije |

Kod upravljanja trećim motorom, kretanje traje dok je taster G ili H pritisnut. Nakon otpuštanja tastera šalje se komanda za zaustavljanje motora.

## Ograničenja i dalji razvoj

- Početni položaj trećeg motora trenutno se softverski postavlja na nulu prilikom pokretanja Arduino programa. To ne predstavlja automatsko pronalaženje fizičkog početnog položaja
- Za pouzdano određivanje početnog položaja planirano je dodavanje graničnog prekidača i implementacija procedure *homing*
https://www.electronic-center.rs/kupi/granicni-krajnji-prekidac-sa-tockicem-me-8108-mikroprekidac-sa-3208
- Maksimalni opseg kretanja trećeg motora trenutno je privremeno podešen i potrebno ga je kalibrisati prema stvarnoj mehaničkoj konstrukciji