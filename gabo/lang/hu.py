"""Magyar"""

MSG = {
    'missing_path': 'Hiányzó útvonal', 'not_dir': 'Nem mappa vagy nem létezik: {0}',
    'target_missing': 'A célmappa nem létezik: {0}', 'not_found': 'Nem található: {0}',
    'not_found_plain': 'Nem található', 'self_copy': 'Mappa nem másolható önmagába: {0}',
    'special_skipped': 'Speciális fájl kihagyva: {0}', 'dir_exists': 'Ugyanilyen nevű mappa létezik: {0}',
    'deleting_source': 'Forrás törlése…', 'internal': 'Belső hiba: {0}',
    'chown_unsupported': 'Tulajdonos váltás ezen a rendszeren nem támogatott',
    'unknown_user': 'Ismeretlen felhasználó: {0}', 'unknown_group': 'Ismeretlen csoport: {0}',
    'bad_length': 'Hibás Content-Length', 'too_large': 'Túl nagy kérés', 'bad_json': 'Hibás JSON',
    'bad_request': 'Érvénytelen kérés', 'login_required': 'Bejelentkezés szükséges',
    'unknown_endpoint': 'Ismeretlen végpont', 'wrong_password': 'Hibás jelszó', 'is_dir': 'Ez egy mappa',
    'text_too_big': 'A fájl túl nagy a szerkesztőhöz (max. 5 MB)', 'binary': 'Bináris fájl, nem szerkeszthető',
    'bad_name': 'Érvénytelen név', 'exists': 'Már létezik: {0}', 'bad_octal': 'Hibás oktális jog: {0}',
    'nothing_selected': 'Nincs kijelölt elem', 'unknown_policy': 'Ismeretlen ütközéskezelés: {0}',
    'items': '{0} elem', 'job_copy': 'Másolás', 'job_move': 'Áthelyezés', 'job_delete': 'Törlés',
    'no_such_job': 'Nincs ilyen feladat', 'length_required': 'Content-Length szükséges',
    'upload_interrupted': 'Megszakadt feltöltés',
    'too_many_logins': 'Túl sok sikertelen belépés. Próbáld újra {0} perc múlva.',
    'not_archive': 'Nem támogatott archívum: {0}', 'unsafe_path': 'Veszélyes útvonal kihagyva: {0}',
    'bad_format': 'Ismeretlen formátum: {0}', 'job_pack': 'Tömörítés', 'job_unpack': 'Kicsomagolás',
    'zip_errors': 'Ezeket nem sikerült beletenni:',
    'bad_name_x': 'Érvénytelen név: {0}', 'dup_target': 'Több elem kapná ugyanezt a nevet: {0}',
    'too_many': 'Túl sok elem egyszerre (max. {0})', 'encrypted': 'Jelszóval védett, nem nyitható meg: {0}',
    'job_extract': 'Kibontás', 'same_file': 'A forrás és a cél ugyanaz a fájl, kihagyva: {0}',
    'selfupdate_off': 'A felületről indított frissítés itt nem érhető el. A szerveren: sudo gabo-commander update',
    'low_space': 'Majdnem betelt a lemez, a kicsomagolás leállt: {0}',
    'link_outside': 'A link a mappán kívülre mutat, kihagyva: {0}',
    'link_target': 'A célban ezen a néven másvalaki linkje van, kihagyva: {0}',
    'link_changed': 'A fájlt megnyitás óta kicserélték, nincs elmentve: {0}',
    'arc_too_big': 'Túl nagy tartalomjegyzék, nem nyitható meg: {0}',
    'changed_packing': '{0}: csomagolás közben megváltozott, a hiányzó rész nullákkal kitöltve',
    'unencodable': 'Nem menthető {0} kódolással: {1}',
    'bad_host': 'Ismeretlen kiszolgálónév: {0}. Állíts be jelszót (sudo gabo-commander password), vagy vedd fel a nevet '
                'a /etc/gabo-commander.env fájlba: GC_ALLOWED_HOSTS={0}',
    'running': 'Gabo Commander {0} fut:', 'user': 'Felhasználó: {0}',
    'no_password': 'Figyelem: nincs jelszó – csak megbízható belső hálózaton használd! (gabo-commander password)',
}

# a rendszer hibaüzenetei
ERRNO = {
    'EACCES': 'Nincs jogosultság', 'EPERM': 'A művelet nem engedélyezett', 'ENOENT': 'Nem található',
    'EEXIST': 'Már létezik', 'ENOSPC': 'Betelt a lemez', 'ENOTEMPTY': 'A mappa nem üres',
    'EROFS': 'Csak olvasható fájlrendszer', 'EBUSY': 'Az erőforrás foglalt', 'EISDIR': 'Ez egy mappa',
    'ENOTDIR': 'Nem mappa', 'EIO': 'I/O hiba', 'ENAMETOOLONG': 'Túl hosszú név',
    'EXDEV': 'Eltérő fájlrendszer', 'EINVAL': 'Érvénytelen paraméter', 'EDQUOT': 'Elfogyott a kvóta',
}
