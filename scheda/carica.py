#!/usr/bin/env python3
"""Fills Giocapensa's App Store listing through the App Store Connect API.

For every language in testi.json it sets name, subtitle and privacy policy URL (app information),
description, keywords, promotional text and support URL (the version being prepared), the 6.9-inch
iPhone screenshots, the 13-inch iPad screenshots (schermate-ipad/), the app previews (anteprime/) and the in-app event
of testi.json («evento», pictures in evento/); it also sets categories and copyright. Price, countries, age rating, app
privacy, review contact and the submission stay manual in App Store Connect.
It can run again at any time: texts are rewritten, screenshots are replaced only where they differ.

Environment: APPSTORE_KEY_ID, APPSTORE_ISSUER_ID, APPSTORE_P8 (text of the .p8 key);
optional VERSIONE (version to fill, e.g. 1.1; default: «versione» of testi.json, else the one being prepared; a version
that does not exist yet is created), USCITA (--invia: release date, e.g. 2026-12-08; default: «uscita» of testi.json; empty: as soon as it is approved),
ASC_API (tests only).
usage: python3 carica.py [folder with testi.json and schermate/] [--stato | --reinvia [--davvero] | --ritira [--davvero] | --invia [--davvero] | --candida [--davvero]]
--ritira takes the version waiting for review out of the queue, so it can change (workflow «Ritiro dalla revisione»).
--evento says what Apple has of the in-app event and sends it to review in a submission of its own (workflow «Invio alla
revisione», branches evento-prova and evento-asc); without --davvero it only reads.
--stato only reads: versions, builds, review submissions and countries, as annotations (workflow «Stato su App Store Connect»).
--reinvia sends a rejected version back to App Review with the review notes of testi.json (workflow «Reinvio alla
revisione»); without --davvero it only reads and says what it would do.
--invia sends the version being prepared to App Review (workflow «Invio alla revisione»): newest ready build, review
notes of testi.json, release date, submission; without --davvero it only reads and says what it would do.
--candida nominates the version for an App Store feature (Featuring → Nominations) with «candidatura» of testi.json and the
release date as publishing date (workflow «Candidatura in evidenza»); without --davvero it only says what it would send.
Messages for the parent are in Italian and go out as GitHub annotations, readable from the API.
"""
import glob, hashlib, http.client, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

API = os.environ.get('ASC_API', 'https://api.appstoreconnect.apple.com').rstrip('/')
DIR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)))
EDITABLE = {'PREPARE_FOR_SUBMISSION', 'READY_FOR_REVIEW', 'DEVELOPER_REJECTED', 'REJECTED', 'METADATA_REJECTED', 'INVALID_BINARY'}
DISPLAY = 'APP_IPHONE_67'            # the 6.9-inch slot of App Store Connect (1320 x 2868)
DISPLAY_IPAD = 'APP_IPAD_PRO_3GEN_129'   # the 13-inch iPad slot (2048 x 2732), needed since the app runs on iPad (1.2)
PREVIEW = 'IPHONE_67'                 # app previews (886 x 1920 videos) for the 6.9-inch iPhone
POSTER = '00:00:07:00'                # the frame shown before the video plays: Peekaboo, pieces going on the house
SUMMARY = []                          # rows for the run page


class Apple(Exception):
    pass


def _esc(s, prop=False):
    s = str(s).replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
    return s.replace(':', '%3A').replace(',', '%2C') if prop else s


def note(kind, title, msg):
    print('::%s title=%s::%s' % (kind, _esc(title, True), _esc(msg)), flush=True)


def fail(msg):
    note('error', 'Scheda App Store', msg)
    sys.exit(1)


_tok = {'t': None, 'at': 0}


def pem(text):
    """The .p8 key as pasted from a phone: extra spaces, blank lines or \\n written out do not matter."""
    t = text.replace('\\n', '\n')
    m = re.search(r'-----BEGIN PRIVATE KEY-----(.*?)-----END PRIVATE KEY-----', t, re.S)
    body = re.sub(r'[^A-Za-z0-9+/=]', '', m.group(1) if m else t)
    return '-----BEGIN PRIVATE KEY-----\n%s\n-----END PRIVATE KEY-----\n' % '\n'.join(body[i:i + 64] for i in range(0, len(body), 64))


def token():
    now = int(time.time())
    if not _tok['t'] or now - _tok['at'] > 600:
        import jwt                    # PyJWT, with cryptography for ES256
        try:
            _tok['t'] = jwt.encode({'iss': os.environ['APPSTORE_ISSUER_ID'].strip(), 'iat': now, 'exp': now + 1080, 'aud': 'appstoreconnect-v1'},
                                   pem(os.environ['APPSTORE_P8']), algorithm='ES256', headers={'kid': re.sub(r'\s', '', os.environ['APPSTORE_KEY_ID']), 'typ': 'JWT'})
        except Exception as e:
            raise Apple('La chiave APPSTORE_P8 non si legge (%s): rimettila copiando tutto il testo del file .p8, comprese le righe BEGIN e END (passi B8 e C1).' % type(e).__name__)
        _tok['at'] = now
    return _tok['t']


def describe(method, path, status, raw):
    try:
        errs = json.loads(raw).get('errors') or []
    except ValueError:
        errs = []
    parts = []
    for e in errs[:4]:
        where = (e.get('source') or {}).get('pointer') or (e.get('source') or {}).get('parameter') or ''
        parts.append(' '.join(x for x in (e.get('code', ''), '-', e.get('detail') or e.get('title') or '', ('(' + where + ')') if where else '') if x))
        for res, sub in (((e.get('meta') or {}).get('associatedErrors')) or {}).items():
            for a in sub[:6]:
                parts.append('[%s] %s %s' % (res.rsplit('/', 1)[-1][:12], a.get('code', ''), a.get('detail') or a.get('title') or ''))
    text = '%s %s → %d: %s' % (method, urllib.parse.unquote(path.replace(API, '')), status, '; '.join(parts) or raw[:300])
    if status == 401:
        text += '. Apple non accetta la chiave: controlla i segreti APPSTORE_KEY_ID, APPSTORE_ISSUER_ID e APPSTORE_P8 (passo C1), senza spazi in più.'
    elif status == 403:
        text += '. Apple rifiuta l\'operazione: la chiave deve avere accesso Admin, e in App Store Connect → Business gli accordi devono essere accettati.'
    return text


def call(method, path, body=None, query=None):
    url = path if path.startswith('http') else API + path
    if query:
        url += ('&' if '?' in url else '?') + urllib.parse.urlencode(query)
    data = None if body is None else json.dumps(body).encode()
    for attempt in range(5):
        req = urllib.request.Request(url, data=data, method=method, headers={'Authorization': 'Bearer ' + token(), 'Content-Type': 'application/json', 'Accept': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read().decode('utf-8', 'replace')
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            if e.code == 401 and attempt < 3:            # Apple now and then refuses a good token: a fresh one usually goes through
                _tok['t'] = None
                time.sleep(4 * (attempt + 1))
                continue
            raise Apple(describe(method, url, e.code, raw))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < 4:
                time.sleep(5 * (attempt + 1))
                continue
            raise Apple('%s %s: Apple non risponde (%s)' % (method, path, e))


def items(path, query=None):
    q = dict(query or {})
    q.setdefault('limit', 50)
    res, out = call('GET', path, query=q), []
    while True:
        out += res.get('data') or []
        nxt = (res.get('links') or {}).get('next')
        if not nxt:
            return out
        res = call('GET', nxt)


def state(x):
    a = x.get('attributes') or {}
    return a.get('appVersionState') or a.get('state') or a.get('appStoreState') or ''


def rel(kind, id_):
    return {'data': {'type': kind, 'id': id_}}


def upsert(kind, have, locale, attrs, parent_rel, parent_kind, parent_id):
    """PATCH the localization of this locale if it exists, else create it."""
    if locale in have:
        call('PATCH', '/v1/%s/%s' % (kind, have[locale]), {'data': {'type': kind, 'id': have[locale], 'attributes': attrs}})
        return have[locale], 'aggiornata'
    a = dict(attrs, locale=locale)
    res = call('POST', '/v1/' + kind, {'data': {'type': kind, 'attributes': a, 'relationships': {parent_rel: rel(parent_kind, parent_id)}}})
    return res['data']['id'], 'aggiunta'


def first_keywords(kw, limit=100):
    """The keywords from the first, whole, within limit bytes: for the case Apple counts bytes and not characters."""
    out = []
    for w in kw.split(','):
        if len(','.join(out + [w]).encode()) > limit:
            break
        out.append(w)
    return ','.join(out)


def builds(app, version):
    """One line on the builds of this version, for the parent; never stops the run."""
    try:
        rows = call('GET', '/v1/builds', query={'filter[app]': app, 'filter[preReleaseVersion.version]': version, 'sort': '-uploadedDate', 'limit': 5}).get('data') or []
    except Apple:
        return
    if not rows:
        note('notice', 'Build', 'Per la versione %s Apple non ha ancora nessuna build: si carica con il flusso «App per iPhone».' % version)
        return
    words = {'VALID': 'pronta: si sceglie nella pagina della versione, sezione Build', 'PROCESSING': 'Apple la sta ancora controllando (di solito 15-60 minuti)',
             'FAILED': 'scartata da Apple: il motivo è nell\'email di Apple', 'INVALID': 'scartata da Apple: il motivo è nell\'email di Apple'}
    a = rows[0]['attributes']
    note('notice', 'Build', 'Ultima build della versione %s: %s, %s.' % (version, a.get('version'), words.get(a.get('processingState'), a.get('processingState'))))


def md5(path):
    return hashlib.md5(open(path, 'rb').read()).hexdigest()


def put_part(op, data):
    """Sends one part of a file to the address Apple gives, with exactly the headers Apple asks for."""
    u = urllib.parse.urlsplit(op['url'])
    chunk = data[op['offset']:op['offset'] + op['length']]
    headers = {h['name']: h['value'] for h in op.get('requestHeaders') or []}
    headers['Content-Length'] = str(len(chunk))
    target = u.path + ('?' + u.query if u.query else '')
    for attempt in range(5):
        conn = (http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection)(u.netloc, timeout=120)
        try:
            conn.request(op.get('method') or 'PUT', target, body=chunk, headers=headers)
            r = conn.getresponse()
            r.read()
            if r.status < 300:
                return
            err = 'HTTP %d' % r.status
        except (OSError, http.client.HTTPException) as e:
            err = str(e)
        finally:
            conn.close()
        if attempt < 4:
            time.sleep(4 * (attempt + 1))
    raise Apple('invio di un file ad Apple non riuscito (%s)' % err)


def upload(set_id, path, checksum):
    data = open(path, 'rb').read()
    res = call('POST', '/v1/appScreenshots', {'data': {'type': 'appScreenshots', 'attributes': {'fileName': os.path.basename(path), 'fileSize': len(data)},
                                                       'relationships': {'appScreenshotSet': rel('appScreenshotSets', set_id)}}})['data']
    for op in res['attributes'].get('uploadOperations') or []:
        put_part(op, data)
    call('PATCH', '/v1/appScreenshots/' + res['id'], {'data': {'type': 'appScreenshots', 'id': res['id'], 'attributes': {'uploaded': True, 'sourceFileChecksum': checksum}}})
    return res['id']


def upload_preview(set_id, path, checksum):
    data = open(path, 'rb').read()
    res = call('POST', '/v1/appPreviews', {'data': {'type': 'appPreviews', 'attributes': {'fileName': os.path.basename(path), 'fileSize': len(data), 'mimeType': 'video/mp4',
                                                                                     'previewFrameTimeCode': POSTER},
                                                    'relationships': {'appPreviewSet': rel('appPreviewSets', set_id)}}})['data']
    for op in res['attributes'].get('uploadOperations') or []:
        put_part(op, data)
    call('PATCH', '/v1/appPreviews/' + res['id'], {'data': {'type': 'appPreviews', 'id': res['id'], 'attributes': {'uploaded': True, 'sourceFileChecksum': checksum}}})
    return res['id']


def media_sets(vloc_id, kind, display, files):
    """Puts these files (in this order) in the set of this display of one language: screenshots or app previews.
    Returns None when Apple already has exactly these files, else (set id, new ids) for the check that follows."""
    if kind == 'shots':
        path, key, attr = 'appScreenshotSets', 'appScreenshots', 'screenshotDisplayType'
    else:
        path, key, attr = 'appPreviewSets', 'appPreviews', 'previewType'
    sets = items('/v1/appStoreVersionLocalizations/%s/%s' % (vloc_id, path))
    s = next((x for x in sets if x['attributes'].get(attr) == display), None)
    if s is None:
        s = call('POST', '/v1/' + path, {'data': {'type': path, 'attributes': {attr: display},
                                                  'relationships': {'appStoreVersionLocalization': rel('appStoreVersionLocalizations', vloc_id)}}})['data']
    old = items('/v1/%s/%s/%s' % (path, s['id'], key))
    sums = [md5(f) for f in files]
    if [x['attributes'].get('sourceFileChecksum') for x in old] == sums and all(((x['attributes'].get('assetDeliveryState') or {}).get('state')) == 'COMPLETE' for x in old):
        return None
    for x in old:
        call('DELETE', '/v1/%s/%s' % (key, x['id']))
    up = upload if kind == 'shots' else upload_preview
    return s['id'], [up(s['id'], f, h) for f, h in zip(files, sums)]


def territories(app):
    av = call('GET', '/v1/apps/%s/appAvailabilityV2' % app)['data']['id']
    on, off = [], []
    for t in items('/v2/appAvailabilities/%s/territoryAvailabilities' % av, {'include': 'territory'}):
        tid = (((t.get('relationships') or {}).get('territory') or {}).get('data') or {}).get('id', '?')
        (on if (t.get('attributes') or {}).get('available') else off).append(tid)
    return sorted(on), sorted(off)


EVENT_OPEN = ('DRAFT', 'READY_FOR_REVIEW', 'REJECTED')


def find_event(app, name):
    ev = [e for e in items('/v1/apps/%s/appEvents' % app) if (e.get('attributes') or {}).get('referenceName') == name]
    return ev[0] if ev else None


def evento(T, app):
    """The in-app event of testi.json («evento»): created if missing, with its schedule in every country where the app is
    sold, its texts in every language and the two pictures (event card 1920 x 1080, details page 1080 x 1920) in evento/.
    It is sent to App Review together with the version, by --invia. An event already in review or approved is left alone."""
    E = T.get('evento')
    if not E:
        return
    card, page = os.path.join(DIR, 'evento', 'card.png'), os.path.join(DIR, 'evento', 'details.png')
    if not (os.path.isfile(card) and os.path.isfile(page)):
        fail('Mancano le immagini dell\'evento in scheda/evento/ (card.png e details.png).')
    ev = find_event(app, E['referenceName'])
    if ev and (ev.get('attributes') or {}).get('eventState') == 'APPROVED':
        # an approved event that is not out yet: Apple lets its dates (still in the future) and countries change, nothing else
        on, _ = territories(app)
        call('PATCH', '/v1/appEvents/' + ev['id'], {'data': {'type': 'appEvents', 'id': ev['id'], 'attributes': {
            'territorySchedules': [{'territories': on, 'publishStart': E['publishStart'], 'eventStart': E['eventStart'], 'eventEnd': E['eventEnd']}]}}})
        note('notice', 'Evento', '«%s» approvato: date portate a pubblicazione %s, inizio %s, fine %s, %d paesi.' % (
            E['referenceName'], E['publishStart'], E['eventStart'], E['eventEnd'], len(on)))
        return
    if ev and (ev.get('attributes') or {}).get('eventState') not in EVENT_OPEN:
        note('notice', 'Evento', '«%s» è %s: non lo tocco.' % (E['referenceName'], ev['attributes'].get('eventState')))
        return
    on, _ = territories(app)
    attrs = {'referenceName': E['referenceName'], 'badge': E['badge'], 'primaryLocale': E['primaryLocale'], 'priority': E['priority'],
             'purpose': E['purpose'], 'purchaseRequirement': E['purchaseRequirement'], 'deepLink': E['deepLink'],
             'territorySchedules': [{'territories': on, 'publishStart': E['publishStart'], 'eventStart': E['eventStart'], 'eventEnd': E['eventEnd']}]}
    if ev:
        call('PATCH', '/v1/appEvents/' + ev['id'], {'data': {'type': 'appEvents', 'id': ev['id'], 'attributes': attrs}})
    else:
        ev = call('POST', '/v1/appEvents', {'data': {'type': 'appEvents', 'attributes': attrs, 'relationships': {'app': rel('apps', app)}}})['data']
    have = {x['attributes']['locale']: x['id'] for x in items('/v1/appEvents/%s/localizations' % ev['id'])}
    sent = 0
    for loc, L in E['lingue'].items():
        lid, _ = upsert('appEventLocalizations', have, loc, {'name': L['name'], 'shortDescription': L['short'], 'longDescription': L['long']}, 'appEvent', 'appEvents', ev['id'])
        old = items('/v1/appEventLocalizations/%s/appEventScreenshots' % lid)
        for kind, path in (('EVENT_CARD', card), ('EVENT_DETAILS_PAGE', page)):
            data = open(path, 'rb').read()
            mine = [x for x in old if (x.get('attributes') or {}).get('appEventAssetType') == kind]
            if len(mine) == 1 and mine[0]['attributes'].get('fileSize') == len(data) and mine[0]['attributes'].get('fileName') == os.path.basename(path) \
                    and ((mine[0]['attributes'].get('assetDeliveryState') or {}).get('state')) == 'COMPLETE':
                continue
            for x in mine:
                call('DELETE', '/v1/appEventScreenshots/' + x['id'])
            res = call('POST', '/v1/appEventScreenshots', {'data': {'type': 'appEventScreenshots', 'attributes': {'fileName': os.path.basename(path), 'fileSize': len(data), 'appEventAssetType': kind},
                                                                    'relationships': {'appEventLocalization': rel('appEventLocalizations', lid)}}})['data']
            for op in res['attributes'].get('uploadOperations') or []:
                put_part(op, data)
            call('PATCH', '/v1/appEventScreenshots/' + res['id'], {'data': {'type': 'appEventScreenshots', 'id': res['id'], 'attributes': {'uploaded': True}}})
            sent += 1
    ev = call('GET', '/v1/appEvents/' + ev['id'])['data']
    note('notice', 'Evento', '«%s» (%s): %s, dal %s al %s in %d paesi, %d lingue, immagini inviate %d.' % (
        E['referenceName'], E['badge'], ev['attributes'].get('eventState'), E['eventStart'][:10], E['eventEnd'][:10], len(on), len(E['lingue']), sent))


def evento_invia(T, davvero):
    """--evento: sends the in-app event of testi.json to App Review in a submission of its own (for when the version has
    already gone without it). First it says what Apple has of the event: state, schedule, texts and pictures per language.
    Without davvero it changes nothing."""
    tit = 'Evento' if davvero else 'Prova dell\'evento'
    E = T.get('evento') or fail('In testi.json non c\'è nessun evento.')
    app = find_app(T)['id']
    if davvero:
        evento(T, app)
    ev = find_event(app, E['referenceName']) or fail('L\'evento «%s» non c\'è in App Store Connect: prima si compila la scheda.' % E['referenceName'])
    a = ev['attributes']
    sch = (a.get('territorySchedules') or [{}])[0]
    note('notice', tit, '«%s»: %s; badge %s, scopo %s, priorità %s, acquisti %s, lingua principale %s; pubblicato dal %s, evento dal %s al %s, %d paesi; collegamento %s' % (
        E['referenceName'], a.get('eventState'), a.get('badge'), a.get('purpose'), a.get('priority'), a.get('purchaseRequirement'), a.get('primaryLocale'),
        sch.get('publishStart'), sch.get('eventStart'), sch.get('eventEnd'), len(sch.get('territories') or []), a.get('deepLink') or 'nessuno'))
    bad = []
    for loc in items('/v1/appEvents/%s/localizations' % ev['id']):
        la = loc['attributes']
        shots = items('/v1/appEventLocalizations/%s/appEventScreenshots' % loc['id'])
        st = ', '.join('%s %s' % ((x['attributes'].get('appEventAssetType') or '?').replace('EVENT_', '').lower(), (x['attributes'].get('assetDeliveryState') or {}).get('state')) for x in shots)
        errs = '; '.join(e.get('code', '') + ' ' + (e.get('description') or '') for x in shots for e in ((x['attributes'].get('assetDeliveryState') or {}).get('errors') or []))
        if len(shots) != 2 or 'COMPLETE' not in st or errs or st.count('COMPLETE') != 2:
            bad.append(la.get('locale'))
        print('%-8s %s | %s | %s | %s %s' % (la.get('locale'), la.get('name'), la.get('shortDescription'), la.get('longDescription'), st, errs), flush=True)
    note('notice' if not bad else 'warning', tit, 'immagini a posto in tutte le lingue' if not bad else 'immagini non pronte in: ' + ', '.join(bad))
    if a.get('eventState') not in EVENT_OPEN:
        note('notice', tit, 'l\'evento è %s: non c\'è niente da inviare.' % a.get('eventState'))
        return
    if not davvero:
        note('notice', tit, 'nessuna modifica: con un push sul ramo evento-asc l\'evento va in revisione in una richiesta sua.')
        return
    subs = [x for x in items('/v1/reviewSubmissions', {'filter[app]': app, 'filter[platform]': 'IOS'}) if state(x) == 'READY_FOR_REVIEW']
    sub = subs[0] if subs else call('POST', '/v1/reviewSubmissions', {'data': {'type': 'reviewSubmissions', 'attributes': {'platform': 'IOS'},
                                                                                'relationships': {'app': rel('apps', app)}}})['data']
    have = call('GET', '/v1/reviewSubmissions/%s/items' % sub['id'], query={'include': 'appEvent', 'limit': 20}).get('data') or []
    if not any((((x.get('relationships') or {}).get('appEvent') or {}).get('data') or {}).get('id') == ev['id'] for x in have):
        call('POST', '/v1/reviewSubmissionItems', {'data': {'type': 'reviewSubmissionItems', 'relationships': {
            'reviewSubmission': rel('reviewSubmissions', sub['id']), 'appEvent': rel('appEvents', ev['id'])}}})
    call('PATCH', '/v1/reviewSubmissions/' + sub['id'], {'data': {'type': 'reviewSubmissions', 'id': sub['id'], 'attributes': {'submitted': True}}})
    time.sleep(5)
    s2 = call('GET', '/v1/reviewSubmissions/' + sub['id'])['data']
    e2 = call('GET', '/v1/appEvents/' + ev['id'])['data']
    note('notice', 'Evento inviato', 'richiesta %s: %s; evento: %s' % (sub['id'], state(s2), e2['attributes'].get('eventState')))


def find_app(T):
    apps = [a for a in call('GET', '/v1/apps', query={'filter[bundleId]': T['bundle']}).get('data') or [] if (a.get('attributes') or {}).get('bundleId') == T['bundle']]
    if not apps:
        fail('In App Store Connect non c\'è ancora un\'app con identificativo %s: creala prima (passo B6), poi rilancia.' % T['bundle'])
    return apps[0]


def stato(T):
    """Read-only (--stato): versions, builds, review submissions and countries as App Store Connect sees them now.
    Each part goes out as annotations; a part Apple refuses becomes a warning and the others still run."""
    app = find_app(T)['id']

    def versioni():
        for v in items('/v1/apps/%s/appStoreVersions' % app, {'filter[platform]': 'IOS'})[:2]:
            b = call('GET', '/v1/appStoreVersions/%s/build' % v['id']).get('data')
            note('notice', 'Versione ' + str(v['attributes'].get('versionString')), '%s; build scelta: %s' % (state(v), b['attributes'].get('version') if b else 'nessuna'))

    def build():
        res = call('GET', '/v1/builds', query={'filter[app]': app, 'sort': '-uploadedDate', 'limit': 3, 'include': 'preReleaseVersion'})   # GitHub keeps 10 notes per step
        pre = {x['id']: (x.get('attributes') or {}).get('version') for x in res.get('included') or [] if x.get('type') == 'preReleaseVersions'}
        for b in res.get('data') or []:
            a = b.get('attributes') or {}
            p = (((b.get('relationships') or {}).get('preReleaseVersion') or {}).get('data') or {}).get('id')
            note('notice', 'Build ' + str(a.get('version')), 'versione %s: %s (caricata %s)' % (pre.get(p, '?'), a.get('processingState'), (a.get('uploadedDate') or '-')[:16]))

    def revisioni():
        for s in sorted(items('/v1/reviewSubmissions', {'filter[app]': app, 'filter[platform]': 'IOS'}), key=lambda x: (x.get('attributes') or {}).get('submittedDate') or '')[-2:]:
            a = s.get('attributes') or {}
            note('notice', 'Revisione', '%s (inviata %s)' % (a.get('state'), (a.get('submittedDate') or '-')[:16]))

    def paesi():
        on, off = territories(app)
        note('notice', 'Paesi', 'disponibile in %d; esclusi: %s' % (len(on), ', '.join(off) or 'nessuno'))

    def eventi():
        for e in items('/v1/apps/%s/appEvents' % app)[-2:]:
            a = e.get('attributes') or {}
            sch = (a.get('territorySchedules') or [{}])[0]
            note('notice', 'Evento', '«%s»: %s (dal %s al %s)' % (a.get('referenceName'), a.get('eventState'), (sch.get('eventStart') or '-')[:10], (sch.get('eventEnd') or '-')[:10]))

    for title, part in (('Versioni', versioni), ('Build', build), ('Revisione', revisioni), ('Paesi', paesi), ('Eventi', eventi)):
        try:
            part()
        except (Apple, KeyError, TypeError) as e:
            note('warning', title, 'non letto: %s' % e)


def reinvia(T, davvero):
    """--reinvia: sends the rejected app version back to App Review, as «Modifica», «Aggiungi alla verifica» and
    the resubmit button do in App Store Connect. It puts T['note_revisione'] in the version's review notes, marks
    the rejected item of the open submission as resolved and submits the submission again; Apple then closes the
    message thread of that submission, so the notes open with a line that points the new reviewer to the answers.
    Without davvero it changes nothing and says what it would do.
    The current notes are never printed (annotations are public): only their length."""
    tit = 'Reinvio' if davvero else 'Prova del reinvio'
    base = (T.get('note_revisione') or '').strip()
    if 'Guideline 1.3' not in base:
        fail('In testi.json mancano le note per la revisione con le risposte sulla categoria Bambini (note_revisione): senza, non reinvio.')
    nuove = ('Resubmission after an information request: the answers to the Kids Category questions (Guideline 1.3) '
             'are repeated at the end of these notes.\n\n' + base)
    if len(nuove) > 4000:
        fail('Le note per la revisione sono lunghe %d caratteri: Apple ne accetta al massimo 4000.' % len(nuove))
    app = find_app(T)['id']
    aperte = items('/v1/reviewSubmissions', {'filter[app]': app, 'filter[platform]': 'IOS', 'filter[state]': 'UNRESOLVED_ISSUES'})
    if len(aperte) != 1:
        fail('Mi aspettavo una sola richiesta di revisione con problemi da risolvere, ne ho trovate %d: non tocco niente.' % len(aperte))
    sub = aperte[0]
    note('notice', tit, 'richiesta %s: %s (inviata %s)' % (sub['id'], state(sub), (sub['attributes'].get('submittedDate') or '-')[:16]))
    res = call('GET', '/v1/reviewSubmissions/%s/items' % sub['id'], query={'include': 'appStoreVersion', 'limit': 50})
    elementi = [x for x in res.get('data') or [] if state(x) != 'REMOVED']
    for x in elementi:
        note('notice', tit, 'elemento %s: %s' % (x['id'], state(x)))
    vers = [x for x in elementi if (((x.get('relationships') or {}).get('appStoreVersion') or {}).get('data') or {}).get('id')]
    if len(elementi) != 1 or len(vers) != 1 or state(vers[0]) not in ('REJECTED', 'READY_FOR_REVIEW'):
        fail('Nella richiesta mi aspettavo solo la versione dell\'app, respinta: trovo altro, quindi non tocco niente.')
    item = vers[0]
    vid = item['relationships']['appStoreVersion']['data']['id']
    ver = call('GET', '/v1/appStoreVersions/' + vid)['data']
    b = call('GET', '/v1/appStoreVersions/%s/build' % vid).get('data')
    note('notice', tit, 'versione %s: %s; build scelta: %s' % (ver['attributes'].get('versionString'), state(ver), b['attributes'].get('version') if b else 'nessuna'))
    if not b:
        fail('La versione non ha una build scelta: non reinvio.')
    det = call('GET', '/v1/appStoreVersions/%s/appStoreReviewDetail' % vid).get('data')
    if not det:
        fail('La versione non ha i dati per la revisione: compilali in App Store Connect, poi rilancia.')
    vecchie = ((det.get('attributes') or {}).get('notes') or '').strip()
    cambia = vecchie != nuove
    note('notice', tit, 'note per la revisione: adesso %d caratteri, %s le risposte sulla categoria Bambini; %s' % (
        len(vecchie), 'con' if 'Guideline 1.3' in vecchie else 'senza',
        'da sostituire con quelle nuove (%d caratteri)' % len(nuove) if cambia else 'già quelle nuove'))
    if not davvero:
        note('notice', tit, 'Prova finita, non ho cambiato niente. Il reinvio vero: %selemento segnato come risolto, richiesta inviata di nuovo.' % ('note nuove, ' if cambia else ''))
        return
    if cambia:
        call('PATCH', '/v1/appStoreReviewDetails/' + det['id'], {'data': {'type': 'appStoreReviewDetails', 'id': det['id'], 'attributes': {'notes': nuove}}})
        note('notice', tit, 'note per la revisione aggiornate')
    if state(item) == 'REJECTED':
        call('PATCH', '/v1/reviewSubmissionItems/' + item['id'], {'data': {'type': 'reviewSubmissionItems', 'id': item['id'], 'attributes': {'resolved': True}}})
        note('notice', tit, 'elemento segnato come risolto')
    call('PATCH', '/v1/reviewSubmissions/' + sub['id'], {'data': {'type': 'reviewSubmissions', 'id': sub['id'], 'attributes': {'submitted': True}}})
    time.sleep(5)
    s2 = call('GET', '/v1/reviewSubmissions/' + sub['id'])['data']
    v2 = call('GET', '/v1/appStoreVersions/' + vid)['data']
    note('notice', 'Reinviata', 'richiesta %s: %s; versione %s: %s' % (sub['id'], state(s2), v2['attributes'].get('versionString'), state(v2)))


def ritira(T, davvero):
    """--ritira: takes the version waiting for App Review out of the queue, as «Remove from Review» does in App Store Connect,
    so that its texts can change; the version goes back to «Developer Rejected» with its build, and --invia sends it again.
    It stops without touching anything unless there is exactly one submission waiting, holding only that version.
    Without davvero it changes nothing and says what it would do."""
    tit = 'Ritiro' if davvero else 'Prova del ritiro'
    want = os.environ.get('VERSIONE', '').strip() or T.get('versione', '')
    app = find_app(T)['id']
    subs = [x for x in items('/v1/reviewSubmissions', {'filter[app]': app, 'filter[platform]': 'IOS'}) if state(x) in ('WAITING_FOR_REVIEW', 'IN_REVIEW')]
    if len(subs) != 1:
        fail('Mi aspettavo una sola richiesta in attesa di revisione, ne ho trovate %d: non tocco niente.' % len(subs))
    sub = subs[0]
    res = call('GET', '/v1/reviewSubmissions/%s/items' % sub['id'], query={'include': 'appStoreVersion,appEvent', 'limit': 50})
    elementi = [x for x in res.get('data') or [] if state(x) != 'REMOVED']
    link = lambda x, k: (((x.get('relationships') or {}).get(k) or {}).get('data') or {}).get('id')
    vers = [link(x, 'appStoreVersion') for x in elementi if link(x, 'appStoreVersion')]
    altro = [x for x in elementi if not link(x, 'appStoreVersion') and not link(x, 'appEvent')]
    if len(vers) != 1 or altro:
        fail('Nella richiesta mi aspettavo la versione dell\'app (ed eventualmente l\'evento): trovo altro, quindi non tocco niente.')
    ver = call('GET', '/v1/appStoreVersions/' + vers[0])['data']
    if ver['attributes'].get('versionString') != want:
        fail('La richiesta in attesa è della versione %s, non della %s: non tocco niente.' % (ver['attributes'].get('versionString'), want))
    note('notice', tit, 'richiesta %s: %s (inviata %s); versione %s: %s' % (sub['id'], state(sub), (sub['attributes'].get('submittedDate') or '-')[:16], want, state(ver)))
    if not davvero:
        note('notice', tit, 'nessuna modifica: con un push sul ramo ritira-asc la versione %s esce dalla coda della revisione e torna modificabile.' % want)
        return
    call('PATCH', '/v1/reviewSubmissions/' + sub['id'], {'data': {'type': 'reviewSubmissions', 'id': sub['id'], 'attributes': {'canceled': True}}})
    for _ in range(12):
        time.sleep(5)
        s2 = call('GET', '/v1/reviewSubmissions/' + sub['id'])['data']
        v2 = call('GET', '/v1/appStoreVersions/' + ver['id'])['data']
        if state(v2) in EDITABLE:
            break
    note('notice', 'Ritirata', 'richiesta %s: %s; versione %s: %s' % (sub['id'], state(s2), want, state(v2)))


def invia(T, davvero):
    """--invia: sends the version being prepared to App Review, as the version page of App Store Connect does: it picks the
    newest build of that version that Apple has finished checking, writes T['note_revisione'] in the review notes, sets the
    release (USCITA: a date, e.g. 2026-12-08, for a scheduled release at 9:00 Italian time; empty: as soon as it is approved),
    then adds the version to a review submission and submits it. Without davvero it changes nothing and says what it would do."""
    tit = 'Invio' if davvero else 'Prova dell\'invio'
    want = os.environ.get('VERSIONE', '').strip() or T.get('versione', '')
    notes = (T.get('note_revisione') or '').strip()
    if not want:
        fail('Manca la versione da inviare: VERSIONE o «versione» in testi.json.')
    if 'Guideline 1.3' not in notes:
        fail('In testi.json mancano le note per la revisione con le risposte sulla categoria Bambini (note_revisione): senza, non invio.')
    app = find_app(T)['id']
    vers = [v for v in items('/v1/apps/%s/appStoreVersions' % app, {'filter[platform]': 'IOS'}) if v['attributes'].get('versionString') == want]
    if not vers:
        fail('La versione %s non c\'è ancora in App Store Connect: prima si compila la scheda (flusso «Scheda App Store»).' % want)
    ver = vers[0]
    if state(ver) not in EDITABLE - {'INVALID_BINARY'}:
        fail('La versione %s è %s: adesso non si può inviare.' % (want, state(ver)))
    rows = call('GET', '/v1/builds', query={'filter[app]': app, 'filter[preReleaseVersion.version]': want, 'filter[processingState]': 'VALID',
                                            'sort': '-uploadedDate', 'limit': 1}).get('data') or []
    if not rows:
        fail('Per la versione %s Apple non ha ancora una build pronta (VALID): si carica con il flusso «App per iPhone» e si aspetta che Apple finisca di controllarla.' % want)
    build = rows[0]
    try:
        det = call('GET', '/v1/appStoreVersions/%s/appStoreReviewDetail' % ver['id']).get('data')
    except Apple:
        det = None
    uscita = os.environ.get('USCITA', '').strip() or T.get('uscita', '')
    if uscita and not re.match(r'^\d{4}-\d{2}-\d{2}$', uscita):
        fail('USCITA deve essere una data come 2026-12-08, non «%s».' % uscita)
    quando = ('il %s alle 9:00 (ora italiana), se approvata prima; altrimenti appena approvata' % uscita) if uscita else 'appena approvata'
    subs = [x for x in items('/v1/reviewSubmissions', {'filter[app]': app, 'filter[platform]': 'IOS'}) if state(x) in ('READY_FOR_REVIEW', 'WAITING_FOR_REVIEW', 'IN_REVIEW', 'UNRESOLVED_ISSUES')]
    busy = [x for x in subs if state(x) != 'READY_FOR_REVIEW']
    if busy:
        fail('C\'è già una richiesta di revisione %s: non ne apro un\'altra.' % state(busy[0]))
    note('notice', tit, 'versione %s (%s): build %s; note per la revisione %d caratteri (dati di contatto %s); uscita %s.' % (
        want, state(ver), build['attributes'].get('version'), len(notes), 'già presenti' if det else 'MANCANTI', quando))
    if not det:
        fail('La versione %s non ha ancora le informazioni per la revisione (nome, telefono, email di contatto): vanno messe una volta in App Store Connect, pagina della versione, sezione «Informazioni per la revisione».' % want)
    if not davvero:
        note('notice', tit, 'nessuna modifica: con un push sul ramo invia-asc sceglie la build, scrive le note, imposta l\'uscita e invia la versione %s alla revisione.' % want)
        return
    call('PATCH', '/v1/appStoreVersions/%s/relationships/build' % ver['id'], rel('builds', build['id']))
    call('PATCH', '/v1/appStoreReviewDetails/' + det['id'], {'data': {'type': 'appStoreReviewDetails', 'id': det['id'], 'attributes': {'notes': notes}}})
    attrs = {'releaseType': 'SCHEDULED', 'earliestReleaseDate': uscita + 'T08:00:00Z'} if uscita else {'releaseType': 'AFTER_APPROVAL'}
    call('PATCH', '/v1/appStoreVersions/' + ver['id'], {'data': {'type': 'appStoreVersions', 'id': ver['id'], 'attributes': attrs}})
    note('notice', tit, 'build %s scelta, note scritte, uscita: %s' % (build['attributes'].get('version'), quando))
    sub = subs[0] if subs else call('POST', '/v1/reviewSubmissions', {'data': {'type': 'reviewSubmissions', 'attributes': {'platform': 'IOS'},
                                                                                'relationships': {'app': rel('apps', app)}}})['data']
    have = call('GET', '/v1/reviewSubmissions/%s/items' % sub['id'], query={'include': 'appStoreVersion', 'limit': 20}).get('data') or []
    if not any((((x.get('relationships') or {}).get('appStoreVersion') or {}).get('data') or {}).get('id') == ver['id'] for x in have):
        call('POST', '/v1/reviewSubmissionItems', {'data': {'type': 'reviewSubmissionItems', 'relationships': {
            'reviewSubmission': rel('reviewSubmissions', sub['id']), 'appStoreVersion': rel('appStoreVersions', ver['id'])}}})
    E = T.get('evento')
    if E:
        try:
            evento(T, app)                           # texts, schedule and link as testi.json says now
            ev = find_event(app, E['referenceName'])
            if not ev:
                note('warning', 'Evento', '«%s» non c\'è in App Store Connect: prima si compila la scheda. Invio la versione senza evento.' % E['referenceName'])
            elif ev['attributes'].get('eventState') in EVENT_OPEN:
                if not any((((x.get('relationships') or {}).get('appEvent') or {}).get('data') or {}).get('id') == ev['id']
                           for x in call('GET', '/v1/reviewSubmissions/%s/items' % sub['id'], query={'include': 'appEvent', 'limit': 20}).get('data') or []):
                    call('POST', '/v1/reviewSubmissionItems', {'data': {'type': 'reviewSubmissionItems', 'relationships': {
                        'reviewSubmission': rel('reviewSubmissions', sub['id']), 'appEvent': rel('appEvents', ev['id'])}}})
                note('notice', tit, 'evento «%s» aggiunto alla richiesta' % E['referenceName'])
            else:
                note('notice', tit, 'evento «%s» già %s: resta com\'è' % (E['referenceName'], ev['attributes'].get('eventState')))
        except Apple as e:
            note('warning', 'Evento', 'non aggiunto alla richiesta (%s): la versione parte lo stesso.' % e)
    call('PATCH', '/v1/reviewSubmissions/' + sub['id'], {'data': {'type': 'reviewSubmissions', 'id': sub['id'], 'attributes': {'submitted': True}}})
    time.sleep(5)
    s2 = call('GET', '/v1/reviewSubmissions/' + sub['id'])['data']
    v2 = call('GET', '/v1/appStoreVersions/' + ver['id'])['data']
    note('notice', 'Inviata', 'richiesta %s: %s; versione %s: %s' % (sub['id'], state(s2), want, state(v2)))


def candida(T, davvero):
    """--candida: nominates the new version for an App Store feature, as App Store Connect → Featuring → Nominations does.
    Apple asks for nominations at least three weeks before the publishing date, which is the release date of testi.json.
    A nomination of the same name that is already there is not sent twice."""
    tit = 'Candidatura' if davvero else 'Prova della candidatura'
    C = T.get('candidatura') or {}
    uscita = os.environ.get('USCITA', '').strip() or T.get('uscita', '')
    if not (C.get('name') and C.get('description') and uscita):
        fail('In testi.json mancano la candidatura (nome e descrizione) o la data d\'uscita: senza, non candido.')
    giorni = (time.mktime(time.strptime(uscita, '%Y-%m-%d')) - time.time()) / 86400
    app = find_app(T)['id']
    old = []
    for st in ('DRAFT', 'SUBMITTED'):
        try:
            old += items('/v1/nominations', {'filter[state]': st, 'filter[relatedApps]': app})
        except Apple as e:
            note('warning', tit, 'candidature esistenti non lette: %s' % e)
    same = [x for x in old if (x.get('attributes') or {}).get('name') == C['name']]
    if same and state(same[0]) == 'SUBMITTED':
        note('notice', tit, 'la candidatura «%s» è già stata inviata il %s: non la rimando.' % (C['name'], ((same[0]['attributes'].get('submittedDate')) or '-')[:10]))
        return
    locales = sorted(T['lingue'])
    attrs = {'name': C['name'], 'type': C.get('type', 'APP_ENHANCEMENTS'), 'description': C['description'], 'notes': C.get('notes') or None,
             'publishStartDate': uscita + 'T08:00:00Z', 'deviceFamilies': ['IPHONE'], 'locales': locales,
             'hasInAppEvents': False, 'launchInSelectMarketsFirst': False, 'preOrderEnabled': False, 'submitted': bool(davvero)}
    note('notice', tit, '%s «%s», uscita %s (fra %d giorni%s), %d lingue, descrizione %d caratteri, note %d.' % (
        attrs['type'], C['name'], uscita, giorni, '' if giorni >= 21 else ': Apple chiede almeno tre settimane, la candidatura vale lo stesso ma ha meno probabilità',
        len(locales), len(C['description']), len(C.get('notes') or '')))
    if not davvero:
        note('notice', tit, 'nessuna modifica: con un push sul ramo candida-asc la candidatura viene inviata ad Apple.')
        return
    if same:
        nid = same[0]['id']
        a2 = {k: v for k, v in attrs.items() if k != 'type'}
        call('PATCH', '/v1/nominations/' + nid, {'data': {'type': 'nominations', 'id': nid, 'attributes': a2}})
    else:
        nid = call('POST', '/v1/nominations', {'data': {'type': 'nominations', 'attributes': attrs,
                                                         'relationships': {'relatedApps': {'data': [{'type': 'apps', 'id': app}]}}}})['data']['id']
    n2 = call('GET', '/v1/nominations/' + nid)['data']
    note('notice', 'Candidatura inviata', '«%s»: %s' % (C['name'], state(n2)))


def main():
    for k in ('APPSTORE_KEY_ID', 'APPSTORE_ISSUER_ID', 'APPSTORE_P8'):
        if not os.environ.get(k, '').strip():
            fail('Manca il segreto %s: aggiungilo in Settings → Secrets and variables → Actions del repository (passo C1).' % k)
    T = json.load(open(os.path.join(DIR, 'testi.json'), encoding='utf-8'))
    if '--stato' in sys.argv[2:]:
        return stato(T)
    if '--reinvia' in sys.argv[2:]:
        return reinvia(T, '--davvero' in sys.argv[2:])
    if '--ritira' in sys.argv[2:]:
        return ritira(T, '--davvero' in sys.argv[2:])
    if '--invia' in sys.argv[2:]:
        return invia(T, '--davvero' in sys.argv[2:])
    if '--evento' in sys.argv[2:]:
        return evento_invia(T, '--davvero' in sys.argv[2:])
    if '--candida' in sys.argv[2:]:
        return candida(T, '--davvero' in sys.argv[2:])
    shots, ipad, video = {}, {}, {}
    for loc, L in T['lingue'].items():
        files = sorted(glob.glob(os.path.join(DIR, 'schermate', L['schermate'], '*.png')))
        if not files:
            fail('Mancano le schermate nella cartella scheda/schermate/%s.' % L['schermate'])
        shots[loc] = files
        ipad[loc] = sorted(glob.glob(os.path.join(DIR, 'schermate-ipad', L['schermate'], '*.jpg')) + glob.glob(os.path.join(DIR, 'schermate-ipad', L['schermate'], '*.png')))
        video[loc] = sorted(glob.glob(os.path.join(DIR, 'anteprime', L['schermate'], '*.mp4')))
    if T.get('ipad') and not all(ipad.values()):
        fail('L\'app gira anche su iPad: mancano le schermate per iPad in scheda/schermate-ipad/ (%s).' % ', '.join(l for l, f in ipad.items() if not f))

    found = find_app(T)
    app = found['id']
    print('App:', found['attributes'].get('name'), app, flush=True)

    # the version being prepared (created if it is missing: only then can the app information change after a release)
    want = os.environ.get('VERSIONE', '').strip() or T.get('versione', '')
    every, created = items('/v1/apps/%s/appStoreVersions' % app, {'filter[platform]': 'IOS'}), False
    vers = [v for v in every if state(v) in EDITABLE and (not want or v['attributes'].get('versionString') == want)]
    if not vers and want and not any(v['attributes'].get('versionString') == want for v in every):
        if any(state(v) in EDITABLE or state(v) in ('WAITING_FOR_REVIEW', 'IN_REVIEW', 'PENDING_DEVELOPER_RELEASE') for v in every):
            fail('Non creo la versione %s: un\'altra versione è ancora in preparazione o in revisione.' % want)
        vers = [call('POST', '/v1/appStoreVersions', {'data': {'type': 'appStoreVersions', 'attributes': {'platform': 'IOS', 'versionString': want},
                                                                'relationships': {'app': rel('apps', app)}}})['data']]
        created = True
        note('notice', 'Versione ' + want, 'creata in App Store Connect: testi e schermate di quella precedente vengono riscritti con quelli di scheda/')
    if not vers:
        fail('Non c\'è nessuna versione %sin preparazione per iPhone: in App Store Connect crea la versione (+ accanto a «App iOS»), poi rilancia.' % (want + ' ' if want else ''))
    ver = vers[0]
    # app information: categories, then name, subtitle, privacy URL in every language
    for attempt in range(7):                      # a version just created gets its own app information after a moment
        infos = [x for x in items('/v1/apps/%s/appInfos' % app) if state(x) in EDITABLE]
        if infos or not created:
            break
        time.sleep(10)
    if not infos:
        fail('Le informazioni dell\'app adesso non si possono modificare (app in revisione o già pubblicata senza una versione nuova).')
    info = infos[0]['id']
    call('PATCH', '/v1/appInfos/' + info, {'data': {'type': 'appInfos', 'id': info, 'relationships': {k: rel('appCategories', v) for k, v in T['categorie'].items()}}})
    print('Categorie:', ', '.join(T['categorie'].values()), flush=True)
    have = {x['attributes']['locale']: x['id'] for x in items('/v1/appInfos/%s/appInfoLocalizations' % info)}
    for loc, L in T['lingue'].items():
        _, what = upsert('appInfoLocalizations', have, loc, {'name': L['name'], 'subtitle': L['subtitle'], 'privacyPolicyUrl': T['url']['privacy']}, 'appInfo', 'appInfos', info)
        print('%-8s nome e sottotitolo: %s' % (loc, what), flush=True)

    # the version being prepared: copyright, texts, screenshots
    print('Versione:', ver['attributes'].get('versionString'), state(ver), flush=True)
    call('PATCH', '/v1/appStoreVersions/' + ver['id'], {'data': {'type': 'appStoreVersions', 'id': ver['id'], 'attributes': {'copyright': T['copyright']}}})
    have = {x['attributes']['locale']: x['id'] for x in items('/v1/appStoreVersions/%s/appStoreVersionLocalizations' % ver['id'])}
    vloc = {}
    for loc, L in T['lingue'].items():
        attrs = {'description': L['description'], 'keywords': L['keywords'], 'promotionalText': L['promotionalText'], 'supportUrl': T['url']['support']}
        if L.get('whatsNew') and ver['attributes'].get('versionString') != '1.0':      # Apple refuses «What's New» on the first version
            attrs['whatsNew'] = L['whatsNew']
        try:
            vloc[loc], what = upsert('appStoreVersionLocalizations', have, loc, attrs, 'appStoreVersion', 'appStoreVersions', ver['id'])
        except Apple as e:
            short = first_keywords(L['keywords'])
            if 'keywords' not in str(e) or short == L['keywords']:
                raise
            vloc[loc], what = upsert('appStoreVersionLocalizations', have, loc, dict(attrs, keywords=short), 'appStoreVersion', 'appStoreVersions', ver['id'])
            note('warning', 'Parole chiave', '%s: Apple ha rifiutato le parole chiave così lunghe, ho messo solo le prime %d. Risposta di Apple: %s' % (loc, short.count(',') + 1, e))
        print('%-8s descrizione e parole chiave: %s' % (loc, what), flush=True)

    sent, same, pending = {'shots': 0, 'ipad': 0, 'video': 0}, {'shots': 0, 'ipad': 0, 'video': 0}, []
    WHAT = {'shots': ('shots', DISPLAY, 'schermate iPhone'), 'ipad': ('shots', DISPLAY_IPAD, 'schermate iPad'), 'video': ('video', PREVIEW, 'video')}
    for group, table in (('shots', shots), ('ipad', ipad), ('video', video)):
        kind, display, label = WHAT[group]
        for loc, files in table.items():
            if not files:
                continue
            got = media_sets(vloc[loc], kind, display, files)
            if got is None:
                same[group] += len(files)
                print('%-8s %s: già questi' % (loc, label), flush=True)
                continue
            sent[group] += len(got[1])
            pending.append((loc, kind, label, got[0], got[1]))
            print('%-8s %s: %d inviati' % (loc, label, len(got[1])), flush=True)

    # Apple checks every image and video: wait for the verdict, then fix the order
    deadline, late = time.time() + 1500, []
    for loc, kind, label, set_id, ids in pending:
        path, key = ('appScreenshotSets', 'appScreenshots') if kind == 'shots' else ('appPreviewSets', 'appPreviews')
        while True:
            now = {x['id']: x for x in items('/v1/%s/%s/%s' % (path, set_id, key))}
            st = {i: ((now.get(i, {}).get('attributes') or {}).get('assetDeliveryState') or {}) for i in ids}
            vs = {i: ((now.get(i, {}).get('attributes') or {}).get('videoDeliveryState') or {}) for i in ids}
            bad = [(i, v) for i, v in list(st.items()) + list(vs.items()) if v.get('state') == 'FAILED']
            if bad:
                why = '; '.join(' '.join(filter(None, (e.get('code'), e.get('description') or e.get('detail')))) for _, v in bad for e in (v.get('errors') or [])) or 'motivo non indicato'
                fail('Apple ha scartato %s di %s (%s): %s' % ('1 file' if len(bad) == 1 else '%d file' % len(bad), loc, label, why))
            if all(v.get('state') == 'COMPLETE' for v in st.values()):
                break
            if time.time() > deadline:
                late.append('%s (%s)' % (loc, label))
                break
            time.sleep(float(os.environ.get('ASC_POLL', 8)))
        if [x for x in now if x in ids] != ids:
            call('PATCH', '/v1/%s/%s/relationships/%s' % (path, set_id, key), {'data': [{'type': key, 'id': i} for i in ids]})
    if late:
        note('warning', 'Schermate e video', 'Apple sta ancora controllando: %s. Di solito finisce da sola; se in App Store Connect restano vuoti, rilancia il flusso.' % ', '.join(late))

    evento(T, app)
    langs = len(T['lingue'])
    note('notice', 'Scheda compilata', '%d lingue: testi, categorie e copyright a posto; inviati %d schermate iPhone, %d schermate iPad, %d video; già presenti %d, %d, %d.' % (
        langs, sent['shots'], sent['ipad'], sent['video'], same['shots'], same['ipad'], same['video']))
    builds(app, ver['attributes'].get('versionString'))
    out = os.environ.get('GITHUB_STEP_SUMMARY')
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            f.write('## Scheda App Store compilata\n\n| Lingua | Nome | Sottotitolo | iPhone | iPad | Video |\n| --- | --- | --- | --- | --- | --- |\n')
            for loc, L in T['lingue'].items():
                f.write('| %s | %s | %s | %d | %d | %d |\n' % (loc, L['name'], L['subtitle'], len(shots[loc]), len(ipad[loc]), len(video[loc])))
            f.write('\nRestano a mano in App Store Connect: classificazione per età, diritti sui contenuti, prezzo e disponibilità, privacy dell\'app, dati per la revisione, build e invio.\n')


if __name__ == '__main__':
    try:
        main()
    except Apple as e:
        fail(str(e))
    except Exception as e:            # the full log cannot be read from outside: say where it broke
        import traceback
        at = traceback.extract_tb(e.__traceback__)[-1]
        fail('Errore inatteso in %s, riga %d (%s): %s: %s' % (os.path.basename(at.filename), at.lineno, at.name, type(e).__name__, e))
