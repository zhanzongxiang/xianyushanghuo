const { packager } = require('@electron/packager');
const { downloadArtifact } = require('@electron/get');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const { promisify } = require('node:util');
const { execFile } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const NAME = 'XianYuMaterialDesktop_v60';

async function main() {
  const backend = path.resolve(process.argv[2] || path.join(ROOT, 'outputs/XianYuMaterialPipeline_v60_electron_backend'));
  const exe = 'XianYuMaterialPipeline_v60_electron_backend.exe';
  const outputRoot = path.resolve(process.argv[3] || path.join(ROOT, 'outputs'));
  const target = path.join(outputRoot, NAME);
  if (fs.existsSync(target) || fs.existsSync(target + '.zip')) throw new Error('Desktop output already exists');
  for (const file of [exe, '_internal']) {
    if (!fs.existsSync(path.join(backend, file))) throw new Error('Missing packaged backend: ' + file);
  }
  const python = path.join(ROOT, '.venv/Scripts/python.exe');
  const stage = fs.mkdtempSync(path.join(os.tmpdir(), 'xianyu-desktop-build-'));
  try {
    console.log('Preparing desktop files...');
    const app = path.join(stage, 'app');
    fs.mkdirSync(app);
    for (const name of ['main.cjs', 'backend.cjs', 'security.cjs', 'app-paths.cjs', 'updates.cjs',
      'preload.cjs', 'update-preload.cjs', 'update.html', 'update.css', 'update-renderer.js']) {
      fs.copyFileSync(path.join(__dirname, name), path.join(app, name));
    }
    fs.writeFileSync(path.join(app, 'package.json'), JSON.stringify({
      name: 'xianyu-material-desktop', version: '0.60.0', main: 'main.cjs',
      description: require('./package.json').description, author: 'XianYu Material Pipeline',
    }, null, 2));
    const cleanBackend = path.join(stage, 'backend');
    fs.mkdirSync(cleanBackend);
    console.log('Copying packaged Python backend...');
    fs.copyFileSync(path.join(backend, exe), path.join(cleanBackend, exe));
    await fs.promises.cp(path.join(backend, '_internal'), path.join(cleanBackend, '_internal'), { recursive: true });
    const electronVersion = require('./package.json').devDependencies.electron;
    console.log('Checking Electron ' + electronVersion + ' download...');
    const electronZip = await downloadArtifact({ version: electronVersion, platform: 'win32', arch: 'x64',
      artifactName: 'electron', checksums: require('electron/checksums.json') });
    console.log('Packaging Electron window...');
    const [built] = await packager({ dir: app, name: 'XianYuMaterialDesktop', platform: 'win32', arch: 'x64',
      electronVersion, electronZipDir: path.dirname(electronZip), out: path.join(stage, 'output'),
      asar: true, overwrite: false,
      appVersion: '0.60.0', appCopyright: 'XianYu Material Pipeline',
      extraResource: [cleanBackend, path.join(ROOT, 'config/test.example.json'),
        path.join(ROOT, 'start_database_tunnel.ps1')],
    });
    await fs.promises.cp(built, target, { recursive: true, errorOnExist: true, force: false });
    fs.copyFileSync(path.join(ROOT, 'config/test.example.json'), path.join(target, 'test.local.json'));
    fs.copyFileSync(path.join(ROOT, 'desktop/README.md'), path.join(target, 'README.md'));
    // Run the actual bundled executable before producing a distributable.
    const checked = await promisify(execFile)(process.execPath, [path.join(__dirname, 'check-desktop.cjs'),
      '--executable', path.join(target, 'XianYuMaterialDesktop.exe')], { timeout: 120000, windowsHide: true });
    console.log(checked.stdout.trim());
    execFileSync(python, [path.join(ROOT, 'package_desktop.py'), target,
      path.join(ROOT, 'config/test.example.json'), target + '.zip'], { stdio: 'inherit', windowsHide: true });
    console.log('Desktop ready: ' + target);
  } finally { fs.rmSync(stage, { recursive: true, force: true }); }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
