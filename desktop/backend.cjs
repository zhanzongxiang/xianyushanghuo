const { spawn } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const { EventEmitter } = require('node:events');
const NEWLINE = String.fromCharCode(10);

class Backend extends EventEmitter {
  constructor(command, args, options = {}) {
    super();
    this.command = command;
    this.args = args;
    this.options = options;
    this.child = null;
  }

  start() {
    const token = randomBytes(32).toString('hex');
    const { env = process.env, cwd } = this.options;
    this.child = spawn(this.command, [...this.args, '--web-ui', '--no-open-browser', '--web-port', '0', '--desktop'], {
      cwd, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
      env: { ...env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8', XIANYU_DESKTOP_TOKEN: token },
    });
    this.exited = new Promise(resolve => this.child.once('exit', (code, signal) => {
      this.dead = true;
      this.emit('exit', code, signal);
      resolve();
    }));
    this.child.stdin.on('error', () => {});
    this.child.stderr.resume();
    return new Promise((resolve, reject) => {
      let buffer = '', done = false;
      const timer = setTimeout(() => finish(new Error('Backend startup timed out')), 60000);
      const exit = () => finish(new Error('Backend exited before startup'));
      const error = () => { this.dead = true; finish(new Error('Backend could not start')); };
      const finish = (failure, origin) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        this.child.removeListener('exit', exit);
        this.child.removeListener('error', error);
        this.child.stdout.removeListener('data', data);
        this.child.stdout.resume();
        if (failure) reject(failure); else { this.origin = origin; resolve(origin); }
      };
      const data = chunk => {
        buffer += chunk.toString('utf8');
        let newline;
        while ((newline = buffer.indexOf(NEWLINE)) !== -1) {
          const line = buffer.slice(0, newline);
          buffer = buffer.slice(newline + 1);
          try {
            const result = JSON.parse(line);
            if (result.event === 'desktop-ready' && result.token === token
              && Number.isInteger(result.port) && result.port > 0 && result.port <= 65535) {
              finish(null, 'http://127.0.0.1:' + result.port);
            }
          } catch {}
        }
        if (buffer.length > 16384) buffer = '';
      };
      this.child.once('error', error);
      this.child.once('exit', exit);
      this.child.stdout.on('data', data);
    });
  }

  async stop() {
    if (!this.child || this.dead) return;
    this.child.stdin.end(JSON.stringify({ command: 'shutdown' }) + NEWLINE);
    await this.exited;
  }

  async prepareUpdate() {
    if (!this.child || this.dead) throw new Error('Backend is unavailable');
    const ticket = randomBytes(16).toString('hex');
    return new Promise((resolve, reject) => {
      let buffer = '';
      const cleanup = () => {
        clearTimeout(timer);
        this.child.stdout.removeListener('data', data);
        this.child.removeListener('exit', exit);
      };
      const exit = () => { cleanup(); reject(new Error('Backend exited before update preparation')); };
      const timer = setTimeout(() => { cleanup(); reject(new Error('Backend update preparation timed out')); }, 10000);
      const data = chunk => {
        buffer += chunk.toString('utf8');
        let newline;
        while ((newline = buffer.indexOf(NEWLINE)) !== -1) {
          const line = buffer.slice(0, newline);
          buffer = buffer.slice(newline + 1);
          try {
            const message = JSON.parse(line);
            if (message.event === 'desktop-update' && message.ticket === ticket && typeof message.accepted === 'boolean') {
              cleanup();
              if (message.accepted) this.exited.then(() => resolve(true));
              else resolve(false);
              return;
            }
          } catch {}
        }
        if (buffer.length > 16384) buffer = '';
      };
      this.child.stdout.on('data', data);
      this.child.once('exit', exit);
      this.child.stdin.write(JSON.stringify({ command: 'prepare-update', ticket }) + NEWLINE);
    });
  }
}

module.exports = { Backend };
