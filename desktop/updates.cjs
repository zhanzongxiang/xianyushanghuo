const { EventEmitter } = require('node:events');

class Updates extends EventEmitter {
  constructor(updater, { version, enabled, beforeInstall, installFailed = () => {} }) {
    super();
    this.updater = updater;
    this.beforeInstall = beforeInstall;
    this.installFailed = installFailed;
    this.state = { phase: enabled ? 'idle' : 'disabled', version, nextVersion: '', percent: 0, error: '' };
    updater.autoDownload = false;
    updater.autoInstallOnAppQuit = false;
    updater.allowPrerelease = false;
    updater.allowDowngrade = false;
    updater.disableWebInstaller = true;
    updater.logger = null;
    updater.on('checking-for-update', () => this.set({ phase: 'checking', error: '' }));
    updater.on('update-available', info => this.set({ phase: 'available', nextVersion: info.version, error: '' }));
    updater.on('update-not-available', () => this.set({ phase: 'current', error: '' }));
    updater.on('download-progress', progress => this.set({ phase: 'downloading',
      percent: Math.max(0, Math.min(100, Number(progress.percent) || 0)) }));
    updater.on('update-downloaded', info => this.set({ phase: 'ready', percent: 100, nextVersion: info.version, error: '' }));
    updater.on('error', () => {
      const installing = this.state.phase === 'installing';
      this.set({ phase: 'error', error: '更新服务暂时不可用，请稍后重试。' });
      if (installing) this.installFailed();
    });
  }

  set(values) { Object.assign(this.state, values); this.emit('change', this.status()); }
  status() { return { ...this.state }; }

  async check() {
    if (!['idle', 'current', 'error', 'available'].includes(this.state.phase)) return this.status();
    this.set({ phase: 'checking', error: '' });
    try { await this.updater.checkForUpdates(); }
    catch { this.set({ phase: 'error', error: '无法检查更新，请检查网络后重试。' }); }
    return this.status();
  }

  async download() {
    if (this.state.phase !== 'available') return this.status();
    this.set({ phase: 'downloading', percent: 0, error: '' });
    try { await this.updater.downloadUpdate(); }
    catch { this.set({ phase: 'error', error: '更新下载失败，请重新检查更新后重试。' }); }
    return this.status();
  }

  async install() {
    if (this.state.phase !== 'ready') return this.status();
    this.set({ phase: 'installing', error: '' });
    let prepared = false;
    try {
      if (!await this.beforeInstall()) {
        this.set({ phase: 'ready', error: '当前任务正在运行或设置尚未保存，请处理完毕后重启更新。' });
        return this.status();
      }
      prepared = true;
      this.updater.quitAndInstall(true, true);
    } catch {
      this.set({ phase: 'ready', error: '安装更新未完成，请稍后重试。' });
      if (prepared) this.installFailed();
    }
    return this.status();
  }
}

module.exports = { Updates };
