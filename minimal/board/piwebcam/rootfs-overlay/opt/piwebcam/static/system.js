
const systemPanel = $('systemPanel');
let previousSystem = null;
let systemPending = false;

function bindTabs(id) {
  const list = $(id);
  const buttons = [...list.querySelectorAll('[role="tab"]')];
  function select(button) {
    buttons.forEach(tab => {
      const active = tab === button;
      tab.setAttribute('aria-selected', active);
      tab.tabIndex = active ? 0 : -1;
      $(tab.getAttribute('aria-controls')).hidden = !active;
    });
    if (id === 'pageTabs' && status) render(status);
    refreshSystem();
    refreshWifi();
  }
  buttons.forEach((button, index) => {
    button.addEventListener('click', () => select(button));
    button.addEventListener('keydown', event => {
      const target = { ArrowLeft: (index + buttons.length - 1) % buttons.length,
        ArrowRight: (index + 1) % buttons.length, Home: 0, End: buttons.length - 1 }[event.key];
      if (target === undefined) return;
      event.preventDefault();
      select(buttons[target]);
      buttons[target].focus();
    });
  });
}

function systemNode(tag, value) {
  const e = document.createElement(tag);
  e.textContent = value ?? '—';
  return e;
}
function printSystem(id, rows) {
  $(id).replaceChildren(...rows.flatMap(([key, value]) => [systemNode('dt', key), systemNode('dd', value)]));
}
function systemTable(id, rows) {
  $(id).replaceChildren(...rows.map(row => {
    const tr = document.createElement('tr');
    tr.append(...row.map(value => systemNode('td', value)));
    return tr;
  }));
}
function displayBytes(value) {
  if (value == null) return '—';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const unit = Math.min(units.length - 1, Math.floor(Math.log(Math.max(1, value)) / Math.log(1024)));
  return (value / 1024 ** unit).toFixed(unit ? 1 : 0) + ' ' + units[unit];
}
function displayTemp(value) { return value == null ? '—' : value.toFixed(1) + ' °C'; }
function displayMhz(value) { return value == null ? '—' : (value / 1000).toFixed(0) + ' MHz'; }
function displayTime(value) { return value == null ? '—' : new Date(value * 1000).toLocaleString(); }
function displayUptime(value) {
  if (value == null) return '—';
  const minutes = Math.floor(value / 60), hours = Math.floor(minutes / 60);
  return [hours >= 24 ? Math.floor(hours / 24) + 'd' : '', hours % 24 + 'h', minutes % 60 + 'm']
    .filter(Boolean).join(' ');
}
function cpuUsage(now, before) {
  if (!before || now.ticks <= before.ticks) return null;
  const usage = (1 - (now.idle - before.idle) / (now.ticks - before.ticks)) * 100;
  return Math.min(100, Math.max(0, usage)).toFixed(1) + '%';
}
function displayRate(value, before, elapsed) {
  return value == null || before == null || value < before || elapsed <= 0 ? '—' :
    displayBytes((value - before) / elapsed) + '/s';
}
function systemMeter(id, used, total) {
  const meter = $(id);
  meter.hidden = !(total > 0 && used >= 0);
  if (!meter.hidden) {
    meter.max = total;
    meter.value = used;
  }
}

function renderSystem(s) {
  const old = previousSystem;
  previousSystem = s;
  const elapsed = old ? s.time - old.time : 0;
  const wifi = s.network.interfaces.find(link => link.wireless || link.name === 'wlan0');
  const hostCpu = s.cpu.cores.find(core => core.name === 'cpu');
  const oldCpu = old?.cpu.cores.find(core => core.name === 'cpu');
  const cpuPercent = hostCpu ? cpuUsage(hostCpu, oldCpu) : null;
  const used = s.memory.MemAvailable == null ? null : s.memory.MemTotal - s.memory.MemAvailable;
  const data = s.storage.volumes.find(volume => volume.mount === '/data');
  printSystem('sysIdentity', [
    ['Board', s.board || '—'], ['Hostname', s.hostname], ['OS', s.os], ['Kernel', s.kernel],
    ['Architecture', s.architecture], ['Uptime', displayUptime(s.uptime)],
    ['Booted', displayTime(s.uptime == null ? null : s.time - s.uptime)], ['Pi clock', displayTime(s.time)]
  ]);
  printSystem('sysHealth', [
    ['CPU usage', cpuPercent || 'Sampling…'], ['Load · 1 / 5 / 15 min', s.cpu.load.join(' / ') || '—'],
    ['Temperature', displayTemp(s.temperature)], ['Memory used', displayBytes(used) + ' / ' + displayBytes(s.memory.MemTotal)],
    ['Photo storage available', displayBytes(data?.free)], ['Wi-Fi', wifi ? wifi.state || '—' : 'Unavailable'],
    ['Wi-Fi addresses', wifi?.addresses.join(', ') || '—'], ['Signal', wifi?.wireless ? wifi.wireless.dbm + ' dBm' : '—']
  ]);
  systemMeter('sysMemoryMeter', used ?? -1, s.memory.MemTotal);
  systemMeter('sysStorageMeter', data?.used ?? -1, data?.total);
  printSystem('sysRam', [
    ['Total', displayBytes(s.memory.MemTotal)], ['Available', displayBytes(s.memory.MemAvailable)],
    ['Cached', displayBytes(s.memory.Cached)], ['Swap free / total', displayBytes(s.memory.SwapFree) + ' / ' + displayBytes(s.memory.SwapTotal)],
    ['CMA free / total', displayBytes(s.memory.CmaFree) + ' / ' + displayBytes(s.memory.CmaTotal)]
  ]);
  systemTable('sysCores', s.cpu.cores.filter(core => core.name !== 'cpu').map(core => [
    core.name, cpuUsage(core, old?.cpu.cores.find(prior => prior.name === core.name)) || '—'
  ]));
  systemTable('sysClocks', Object.entries(s.cpu.frequencies).map(([name, value]) => [
    name, value.cores || '—', displayMhz(value.current_khz), displayMhz(value.min_khz),
    displayMhz(value.max_khz), value.governor || '—'
  ]));
  printSystem('sysThermals', s.hardware.thermal.map(zone => [zone.type, displayTemp(zone.temp)]));
  printSystem('sysCard', [['SD card', s.storage.sd.name || '—'], ['Capacity', displayBytes(s.storage.sd.bytes)]]);
  systemTable('sysVolumes', s.storage.volumes.map(v => [
    v.mount, v.source, v.type, v.read_only ? 'Read-only' : 'Read/write',
    displayBytes(v.used), displayBytes(v.free), displayBytes(v.total)
  ]));
  systemTable('sysDevices', s.hardware.usb.map(d => [
    d.name, d.id, [d.manufacturer, d.product].filter(Boolean).join(' ') || '—', d.speed ? d.speed + ' Mb/s' : '—'
  ]));
  $('sysCpuInfo').textContent = s.cpu.info.join('\n') || 'Unavailable';
  $('sysMemoryDetails').textContent = Object.entries(s.memory)
    .map(([name, amount]) => name + ': ' +
      (/^(HugePages_|HardwareCorruptedPages$)/.test(name) ? amount : displayBytes(amount))).join('\n') || 'Unavailable';
  $('sysPressure').textContent = Object.entries(s.pressure).map(([name, value]) => name + '\n' + (value || 'Unavailable')).join('\n\n');
  $('sysDiskIO').textContent = s.storage.io.join('\n') || 'Unavailable';
  $('sysMountOptions').textContent = s.storage.volumes.map(v => v.mount + '  ' + v.options).join('\n') || 'Unavailable';
  $('sysModules').textContent = s.hardware.modules.join('\n') || 'None reported';
  systemTable('sysLinks', s.network.interfaces.map(link => [
    link.name, link.state || '—', link.mac || '—', link.mtu, link.addresses.join(', ') || '—',
    link.wireless ? link.wireless.dbm + ' dBm' : '—'
  ]));
  systemTable('sysTraffic', s.network.interfaces.map(link => {
    const before = old?.network.interfaces.find(previous => previous.name === link.name);
    return [link.name, displayRate(link.rx_bytes, before?.rx_bytes, elapsed), displayRate(link.tx_bytes, before?.tx_bytes, elapsed),
      displayBytes(link.rx_bytes), displayBytes(link.tx_bytes), link.rx_packets, link.tx_packets,
      (link.rx_errors ?? '—') + ' / ' + (link.tx_errors ?? '—'),
      (link.rx_dropped ?? '—') + ' / ' + (link.tx_dropped ?? '—')];
  }));
  printSystem('sysDns', [['Name servers', s.network.dns.join(', ') || '—']]);
  $('sysRoutes').textContent = 'IPv4\n' + (s.network.routes4.join('\n') || 'None reported') +
    '\n\nIPv6\n' + (s.network.routes6.join('\n') || 'None reported');
  const cameraMode = {webcam: 'Webcam', photo: 'Camera', screen: 'Screen', switching: 'Switching'};
  printSystem('sysCamera', [['Mode', cameraMode[s.camera.mode] || s.camera.mode], ['Camera', s.camera.model || '—'],
    ['Sensor resolution', s.camera.sensor?.join(' × ') || '—'], ['USB', s.camera.usb],
    ['Webcam service', s.camera.uvc_service], ['Current task', s.camera.busy || 'Idle'], ['Error', s.camera.error || 'None']]);
  systemTable('sysMedia', s.hardware.media.map(d => [d.node, d.name || '—']));
  systemTable('sysProcesses', s.processes.map(p => [p.pid, p.name, p.state, p.cpu_seconds.toFixed(1) + ' s', displayBytes(p.rss)]));
  $('sysProcessCount').textContent = s.processes.length;
}

async function refreshSystem() {
  if (systemPanel.hidden || document.hidden || systemPending) return;
  systemPending = true;
  try {
    const s = await api('/api/monitor', { signal: AbortSignal.timeout(4500) });
    renderSystem(s);
    $('systemUpdated').textContent = 'Updated ' + new Date(s.time * 1000).toLocaleTimeString();
    $('systemError').hidden = true;
    if ($('systemLogs').open && !$('systemServices').hidden) {
      const response = await fetch('/api/log', { signal: AbortSignal.timeout(4500) });
      if (response.ok) $('systemLogText').textContent = await response.text();
    }
  } catch (error) {
    $('systemError').hidden = false;
  } finally {
    systemPending = false;
  }
}

let wifiToken = null, wifiAttempt = null, wifiPending = false, wifiSubmitting = false;

function wifiMessage(message, error = false) {
  $('wifiMessage').className = error ? 'error' : 'note';
  $('wifiMessage').textContent = message || '';
  $('wifiMessage').hidden = !message;
}

function wifiButtons(disabled) {
  $('wifiConnect').disabled = disabled;
  $('wifiRetry').disabled = disabled;
}

function renderWifi(state) {
  $('wifiConnection').textContent = state.setup ? 'Setup hotspot active' : state.connected ? 'Connected' : 'Disconnected';
  $('wifiNetwork').textContent = state.ssid || '—';
  $('wifiIp').textContent = state.ip || '—';
  $('wifiProfiles').textContent = state.saved?.join(', ') || 'None';
  $('wifiHotspot').textContent = state.hotspot || '—';
  $('wifiInstructions').textContent = state.setup
    ? 'Choose a 2.4 GHz network. The hotspot will close while the Pi tests the connection.'
    : 'If Wi-Fi is unavailable, join the setup hotspot and open http://192.168.4.1/ to configure a network.';
  $('wifiSetup').hidden = !state.setup;
  if (!state.setup) {
    wifiToken = null;
    wifiAttempt = null;
    return;
  }
  if (wifiAttempt && wifiAttempt === state.token) return;
  if (wifiToken !== state.token) {
    $('wifiNetworks').replaceChildren(...state.networks.map(ssid => {
      const option = document.createElement('option');
      option.value = ssid;
      return option;
    }));
    wifiMessage(state.message, !!state.message);
  }
  wifiToken = state.token;
  wifiAttempt = null;
  wifiButtons(wifiSubmitting || !wifiToken);
}

async function refreshWifi() {
  if ($('wifiPanel').hidden || document.hidden || wifiPending || wifiSubmitting) return;
  wifiPending = true;
  try {
    renderWifi(await api('/api/wifi', { signal: AbortSignal.timeout(6500) }));
  } catch (error) {
    if (!wifiAttempt) {
      $('wifiConnection').textContent = 'Unavailable';
      $('wifiInstructions').textContent = error.message;
      wifiButtons(true);
    }
  } finally {
    wifiPending = false;
  }
}

async function submitWifi(action) {
  if (!wifiToken || wifiSubmitting || wifiAttempt) return;
  wifiSubmitting = true;
  wifiButtons(true);
  const token = wifiToken;
  try {
    const body = {token, action};
    if (action === 'connect') Object.assign(body, {
      ssid: $('wifiSsid').value,
      password: $('wifiPassword').value,
      hidden: $('wifiHidden').checked ? 'yes' : 'no',
    });
    const response = await post('/api/wifi', body);
    wifiAttempt = token;
    $('wifiPassword').value = '';
    wifiMessage(response.message);
  } catch (error) {
    wifiMessage(error.message, true);
    wifiButtons(false);
  } finally {
    wifiSubmitting = false;
    refreshWifi();
  }
}

bindTabs('pageTabs');
bindTabs('systemTabs');
$('wifiForm').addEventListener('submit', event => {
  event.preventDefault();
  submitWifi('connect');
});
$('wifiRetry').addEventListener('click', () => submitWifi('retry'));
if (location.hostname === '192.168.4.1') $('wifiTab').click();
$('systemLogs').addEventListener('toggle', refreshSystem);
document.addEventListener('visibilitychange', refreshSystem);
document.addEventListener('visibilitychange', refreshWifi);
setInterval(refreshSystem, 5000);
setInterval(refreshWifi, 5000);
