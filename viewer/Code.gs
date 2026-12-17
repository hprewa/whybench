/**
 * whybench trace viewer: server side.
 *
 * A container-bound script on a Google Sheet with three tabs:
 *   Runs    the table written by `whybench viewer-export` (one row per answer)
 *   Config  repo (owner/name) and ref (the tag or commit the traces are read from)
 *   Notes   audit notes, appended by saveNote
 *
 * Full traces are not stored in the Sheet: each is fetched on demand from the public
 * repository at the pinned ref. Anyone can read; only someone with the notes key can write a
 * note. Everyone can open a prefilled GitHub issue from a task.
 */

var RUNS_SHEET = 'Runs';
var CONFIG_SHEET = 'Config';
var NOTES_SHEET = 'Notes';
var NOTE_HEADER = ['saved_at', 'run', 'system', 'task_id', 'repeat', 'category', 'note', 'trace_path'];
var CATEGORIES = ['grader bug', 'unclear prompt', 'real cause in a quiet week', 'harness or limits',
                  'leakage or reward hacking', 'task too easy or impossible', 'other'];
var TRACE_PATH = /^results\/[A-Za-z0-9._\-\/]+\/traces\/[A-Za-z0-9._\-]+\.json$/;

function doGet() {
  return HtmlService.createTemplateFromFile('Index').evaluate()
      .setTitle('whybench traces')
      .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

function include(name) {
  return HtmlService.createHtmlOutputFromFile(name).getContent();
}

function config_() {
  var sheet = SpreadsheetApp.getActive().getSheetByName(CONFIG_SHEET);
  var out = {repo: 'hprewa/whybench', ref: 'main'};
  if (!sheet) return out;
  sheet.getDataRange().getValues().forEach(function (row) {
    if (row[0]) out[String(row[0]).trim()] = String(row[1]).trim();
  });
  return out;
}

/** Everything the main screen needs: the rows, the settings and the note categories. */
function getData() {
  var cache = CacheService.getScriptCache();
  var hit = cache.get('rows');
  var rows;
  if (hit) {
    rows = JSON.parse(hit);
  } else {
    var values = SpreadsheetApp.getActive().getSheetByName(RUNS_SHEET).getDataRange().getValues();
    var head = values.shift().map(String);
    rows = values.filter(function (v) { return v[0] !== ''; }).map(function (v) {
      var o = {};
      head.forEach(function (h, i) { o[h] = v[i]; });
      return o;
    });
    var text = JSON.stringify(rows);
    if (text.length < 95000) cache.put('rows', text, 300);
  }
  var cfg = config_();
  return {rows: rows, repo: cfg.repo, ref: cfg.ref, categories: CATEGORIES,
          canWrite: !!PropertiesService.getScriptProperties().getProperty('NOTES_KEY')};
}

/** One trace, read from the repository at the pinned ref. Only trace paths are fetched. */
function getTrace(path) {
  if (!TRACE_PATH.test(path) || path.indexOf('..') !== -1) {
    throw new Error('Not a trace path: ' + path);
  }
  var cfg = config_();
  var key = 't:' + Utilities.base64EncodeWebSafe(
      Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, cfg.ref + ':' + path));
  var cache = CacheService.getScriptCache();
  var hit = cache.get(key);
  if (hit) return hit;
  var url = 'https://raw.githubusercontent.com/' + cfg.repo + '/' + cfg.ref + '/' + path;
  var response = UrlFetchApp.fetch(url, {muteHttpExceptions: true});
  if (response.getResponseCode() !== 200) {
    throw new Error('Could not read the trace (' + response.getResponseCode() + '): ' + url);
  }
  var text = response.getContentText();
  if (text.length < 95000) cache.put(key, text, 21600);
  return text;
}

/** The notes saved for one answer. */
function getNotes(run, taskId, repeat) {
  var sheet = SpreadsheetApp.getActive().getSheetByName(NOTES_SHEET);
  if (!sheet || sheet.getLastRow() < 2) return [];
  return sheet.getRange(2, 1, sheet.getLastRow() - 1, NOTE_HEADER.length).getValues()
      .filter(function (r) { return r[1] === run && r[3] === taskId && String(r[4]) === String(repeat); })
      .map(function (r) {
        return {saved_at: r[0] instanceof Date ? r[0].toISOString() : String(r[0]),
                category: r[5], note: r[6]};
      });
}

/** Save an audit note. Needs the notes key (Script Properties: NOTES_KEY). */
function saveNote(note, key) {
  var expected = PropertiesService.getScriptProperties().getProperty('NOTES_KEY');
  if (!expected || key !== expected) throw new Error('Wrong or missing notes key.');
  if (CATEGORIES.indexOf(note.category) === -1) throw new Error('Unknown category.');
  var text = String(note.note || '').slice(0, 5000);
  if (!text.trim()) throw new Error('The note is empty.');
  var ss = SpreadsheetApp.getActive();
  var sheet = ss.getSheetByName(NOTES_SHEET) || ss.insertSheet(NOTES_SHEET);
  if (sheet.getLastRow() === 0) sheet.appendRow(NOTE_HEADER);
  var lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    // A leading apostrophe stops the Sheet reading a note as a formula.
    var safe = function (v) { v = String(v); return /^[=+\-@]/.test(v) ? "'" + v : v; };
    sheet.appendRow([new Date(), safe(note.run), safe(note.system), safe(note.task_id),
                     safe(note.repeat), note.category, safe(text), safe(note.trace_path)]);
  } finally {
    lock.releaseLock();
  }
  return getNotes(note.run, note.task_id, note.repeat);
}

/** Every note as CSV, to file as issues or to commit to docs/ with the audit. */
function exportNotesCsv(key) {
  var expected = PropertiesService.getScriptProperties().getProperty('NOTES_KEY');
  if (!expected || key !== expected) throw new Error('Wrong or missing notes key.');
  var sheet = SpreadsheetApp.getActive().getSheetByName(NOTES_SHEET);
  if (!sheet) return NOTE_HEADER.join(',') + '\n';
  return sheet.getDataRange().getValues().map(function (r) {
    return r.map(function (v) {
      v = v instanceof Date ? v.toISOString() : String(v);
      return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
    }).join(',');
  }).join('\n') + '\n';
}

/** Run once from the editor: create the tabs the viewer expects. */
function setUp() {
  var ss = SpreadsheetApp.getActive();
  if (!ss.getSheetByName(RUNS_SHEET)) ss.insertSheet(RUNS_SHEET);
  var cfg = ss.getSheetByName(CONFIG_SHEET) || ss.insertSheet(CONFIG_SHEET);
  if (cfg.getLastRow() === 0) cfg.getRange(1, 1, 2, 2).setValues([['repo', 'hprewa/whybench'], ['ref', 'main']]);
  var notes = ss.getSheetByName(NOTES_SHEET) || ss.insertSheet(NOTES_SHEET);
  if (notes.getLastRow() === 0) notes.appendRow(NOTE_HEADER);
}
