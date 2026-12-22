const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { build, Platform, Arch } = require('electron-builder');

const ROOT = path.resolve(__dirname, '..');
const VERSION = require('./package.json').version;
const run = promisify(execFile);

async function main() {
  const backend = path.resolve(process.argv[2] || path.join(ROOT, 'outputs/XianYuMaterialPipeline_v69_product_workflow_backend'));
  const output = path.resolve(process.argv[3] || path.join(ROOT, 'outputs/XianYuMaterialDesktop_v69_installer'));
  const python = path.join(ROOT, '.venv/Scripts/python.exe');
  const executable = path.join(backend, 'XianYuMaterialPipeline_v69_product_workflow_backend.exe');
  if (fs.existsSync(output)) throw new Error('Installer output already exists. Select a new version.');
  if (!fs.existsSync(executable)) throw new Error('Packaged backend is missing.');
  const stage = fs.mkdtempSync(path.join(os.tmpdir(), 'xianyu-installer-build-'));
  try {
    const app = path.join(stage, 'app');
    fs.mkdirSync(app);
    for (const name of ['main.cjs', 'backend.cjs', 'security.cjs', 'app-paths.cjs', 'updates.cjs',
      'preload.cjs', 'update-preload.cjs', 'update.html', 'update.css', 'update-renderer.js', 'package-lock.json']) {
      fs.copyFileSync(path.join(__dirname, name), path.join(app, name));
    }
    const manifest = { ...require('./package.json'), distribution: 'installer',
      author: 'XianYu Material Pipeline', license: 'UNLICENSED' };
    fs.writeFileSync(path.join(app, 'package.json'), JSON.stringify(manifest, null, 2));
    const npm = process.env.npm_execpath || path.join(path.dirname(process.execPath), 'node_modules/npm/bin/npm-cli.js');
    console.log('Installing isolated production dependencies...');
    await run(process.execPath, [npm, 'ci', '--omit=dev', '--ignore-scripts', '--no-audit', '--no-fund'],
      { cwd: app, windowsHide: true, timeout: 180000 });
    const cleanBackend = path.join(stage, 'backend');
    fs.mkdirSync(cleanBackend);
    fs.copyFileSync(executable, path.join(cleanBackend, 'XianYuMaterialPipeline.exe'));
    await fs.promises.cp(path.join(backend, '_internal'), path.join(cleanBackend, '_internal'), { recursive: true });
    console.log('Building single-file NSIS installer...');
    await build({ targets: Platform.WINDOWS.createTarget('nsis', Arch.x64), publish: 'never',
      projectDir: stage, config: {
        appId: 'io.github.zhanzongxiang.xianyumaterialdesktop', productName: 'XianYuMaterialDesktop',
        directories: { app, output }, electronVersion: require('./package.json').devDependencies.electron,
        electronDist: path.join(__dirname, 'node_modules/electron/dist'),
        asar: true, npmRebuild: false, buildDependenciesFromSource: false,
        files: ['*.cjs', 'update.html', 'update.css', 'update-renderer.js', 'package.json', 'node_modules/**/*'],
        extraResources: [{ from: cleanBackend, to: 'backend' },
          { from: path.join(ROOT, 'config/test.example.json'), to: 'test.example.json' },
          { from: path.join(ROOT, 'start_database_tunnel.ps1'), to: 'start_database_tunnel.ps1' }],
        publish: [{ provider: 'github', owner: 'zhanzongxiang', repo: 'xianyushanghuo', releaseType: 'release' }],
        artifactName: 'XianYuMaterialDesktop-Setup-${version}.${ext}',
        win: { executableName: 'XianYuMaterialDesktop', signExecutable: false },
        afterPack: async context => {
          const defaultApp = path.join(context.appOutDir, 'resources/default_app.asar');
          if (fs.existsSync(defaultApp)) fs.unlinkSync(defaultApp);
        },
        nsis: { oneClick: false, perMachine: false, allowElevation: false,
          include: path.join(__dirname, 'installer.nsh'),
          allowToChangeInstallationDirectory: true, createDesktopShortcut: true, createStartMenuShortcut: true,
          shortcutName: '闲鱼素材工作台', uninstallDisplayName: '闲鱼素材工作台',
          deleteAppDataOnUninstall: false, runAfterFinish: false,
          installerLanguages: ['zh_CN', 'en_US'] },
      },
    });
    console.log('Checking clean installer distribution...');
    const validation = await run(python, [path.join(ROOT, 'package_desktop.py'), path.join(output, 'win-unpacked'),
      path.join(ROOT, 'config/test.example.json'), '--validate-installer'], { cwd: ROOT, windowsHide: true });
    console.log(validation.stdout.trim());
    const checked = await run(process.execPath, [path.join(__dirname, 'check-desktop.cjs'), '--executable',
      path.join(output, 'win-unpacked/XianYuMaterialDesktop.exe')], { cwd: ROOT, timeout: 120000, windowsHide: true });
    console.log(checked.stdout.trim());
    console.log('Installer ready: ' + path.join(output, `XianYuMaterialDesktop-Setup-${VERSION}.exe`));
  } finally { fs.rmSync(stage, { recursive: true, force: true }); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
