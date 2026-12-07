/* Интерфейс пункта 5. Анализ выполняется внешним модулем через /api/analyze. */
const MAX_BYTES = 10 * 1024 * 1024;
const $ = (id) => document.getElementById(id);
let selectedFile = null;
let currentReport = null;
let busy = false;
let generation = 0;
const labels = { probable_cause: 'Вероятная причина найдена', no_failure: 'Признаков сбоя нет', insufficient_data: 'Недостаточно данных' };

function message(text = '', error = false) {
  $('message').textContent = text;
  $('message').className = error ? 'message error' : 'message';
}
function clearResult() {
  currentReport = null;
  $('result').hidden = true;
  $('empty').hidden = false;
  $('download').disabled = true;
}
function setBusy(value) {
  busy = value;
  $('analyze').disabled = busy || !selectedFile;
  $('analyze').textContent = busy ? 'Идёт обработка…' : 'Анализировать файл';
  $('demo').disabled = busy;
  document.querySelector('.result-panel').setAttribute('aria-busy', String(value));
}
function selectFile(file) {
  generation++;
  clearResult();
  message();
  selectedFile = null;
  $('file-info').textContent = 'Файл не выбран';
  if (file) {
    if (!/\.(txt|log)$/i.test(file.name)) message('Выберите файл с расширением .txt или .log.', true);
    else if (file.size > MAX_BYTES) message('Файл превышает ограничение 10 МБ.', true);
    else if (!file.size) message('Файл пустой. Выберите лог с записями.', true);
    else {
      selectedFile = file;
      $('file-info').textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} КБ`;
    }
  }
  $('analyze').disabled = busy || !selectedFile;
}
function validateResult(data) {
  if (!data || !Object.hasOwn(labels, data.status) ||
      !(data.cause === null || typeof data.cause === 'string') ||
      !(data.component === null || typeof data.component === 'string') ||
      typeof data.explanation !== 'string' || !data.explanation.trim() ||
      !Array.isArray(data.evidence) || data.evidence.some(e => !e || !Number.isInteger(e.line) || e.line < 1 || typeof e.text !== 'string') ||
      (data.status === 'probable_cause' && (!data.cause?.trim() || !data.component?.trim() || !data.evidence.length))) {
    throw new Error('Анализатор вернул результат неверного формата. Проверьте контракт API в README.');
  }
  return data;
}
function render(data, fileName, demo = false) {
  validateResult(data);
  currentReport = { schema_version: 1, file_name: fileName, demonstration: demo, analyzed_at: new Date().toISOString(), ...data };
  // Метаданные источника определяет интерфейс, а не внешний ответ.
  currentReport.file_name = fileName;
  currentReport.demonstration = demo;
  $('status').textContent = labels[data.status];
  $('status').className = `badge ${data.status === 'no_failure' ? 'ok' : data.status === 'insufficient_data' ? 'unknown' : ''}`;
  $('source').textContent = fileName;
  $('demo-notice').hidden = !demo;
  $('cause').textContent = data.cause || labels[data.status];
  $('component').textContent = data.component || 'Не определён';
  $('explanation').textContent = data.explanation;
  $('evidence').replaceChildren();
  data.evidence.forEach((entry) => {
    const item = document.createElement('li');
    const number = document.createElement('span');
    number.className = 'line-number';
    number.textContent = `#${entry.line}`;
    const code = document.createElement('code');
    code.textContent = entry.text; // Логи могут содержать HTML: выводим только текст.
    item.append(number, code);
    $('evidence').append(item);
  });
  $('evidence-count').textContent = `${data.evidence.length} строк`;
  $('no-evidence').hidden = data.evidence.length > 0;
  $('empty').hidden = true;
  $('result').hidden = false;
  $('download').disabled = false;
}

$('log-file').addEventListener('change', (event) => selectFile(event.target.files[0]));
for (const type of ['dragenter', 'dragover']) $('dropzone').addEventListener(type, (event) => {
  event.preventDefault();
  $('dropzone').classList.add('dragging');
});
for (const type of ['dragleave', 'drop']) $('dropzone').addEventListener(type, (event) => {
  event.preventDefault();
  $('dropzone').classList.remove('dragging');
});
$('dropzone').addEventListener('drop', (event) => {
  $('log-file').value = '';
  if (event.dataTransfer.files.length !== 1) {
    selectFile(null);
    message('Загрузите один файл за раз.', true);
    return;
  }
  selectFile(event.dataTransfer.files[0]);
});

$('upload-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!selectedFile || busy) return;
  const file = selectedFile;
  const requestGeneration = generation;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 60000);
  clearResult();
  setBusy(true);
  message('Передаём файл анализатору…');
  try {
    const bytes = await file.arrayBuffer();
    let text;
    try { text = new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { throw new Error('Не удалось прочитать UTF-8. Сохраните лог в кодировке UTF-8.'); }
    if (!text.trim()) throw new Error('В файле нет записей: только пробелы или переносы строк.');
    if (text.includes('\0')) throw new Error('Файл содержит бинарные данные. Выберите текстовый лог.');
    const response = await fetch('/api/analyze', {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent(file.name) },
      body: bytes, signal: controller.signal,
    });
    let data;
    try { data = await response.json(); }
    catch { throw new Error('Сервер вернул ответ, который не является JSON.'); }
    if (!response.ok) throw new Error(typeof data.error === 'string' ? data.error : `Ошибка сервера (${response.status}).`);
    if (requestGeneration !== generation) return;
    render(data, file.name);
    message('Разбор готов. Результат можно скачать в JSON.');
  } catch (error) {
    if (requestGeneration !== generation) return;
    message(error.name === 'AbortError' ? 'Время ожидания истекло (60 секунд). Попробуйте ещё раз.' : error instanceof TypeError ? 'Нет связи с сервером. Проверьте, что server.py запущен.' : error.message, true);
  } finally {
    clearTimeout(timeout);
    setBusy(false);
    if (requestGeneration !== generation && selectedFile) message('Выбран другой файл. Нажмите «Анализировать файл».');
  }
});

$('demo').addEventListener('click', async () => {
  if (busy) return;
  const requestGeneration = generation;
  clearResult();
  setBusy(true);
  message();
  try {
    const response = await fetch('/examples/result.json');
    if (!response.ok) throw new Error('Не удалось загрузить демонстрационный пример.');
    const data = await response.json();
    if (requestGeneration === generation) render(data, 'demo.log', true);
  } catch (error) { if (requestGeneration === generation) message(error.message, true); }
  finally { setBusy(false); }
});

$('download').addEventListener('click', () => {
  if (!currentReport) return;
  const blob = new Blob([JSON.stringify(currentReport, null, 2) + '\n'], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${currentReport.file_name.replace(/\.(txt|log)$/i, '')}.analysis.json`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
