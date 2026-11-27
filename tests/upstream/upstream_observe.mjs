// 用已构建的 SDK 驱动真正的 dsh 进程，不读取回放快照。
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const [build, workspace, endpoint, model, prompt] = process.argv.slice(2)
const { DeepSeekHarness } = await import(pathToFileURL(resolve(build, 'packages/sdk/client/lib/index.js')).href)
const harness = new DeepSeekHarness({
  dshBin: resolve(build, 'apps/cli/lib/bin.js'), profile: 'sdk-minimal',
  cwd: workspace, processCwd: workspace, dshHome: resolve(workspace, '.dsh'),
  provider: 'deepseek-official', model,
  env: { ...process.env, DEEPSEEK_BASE_URL: endpoint, DEEPSEEK_API_KEY: 'loopback-fixture' },
  initializeTimeoutMs: 12000, requestTimeoutMs: 12000,
})
let result
try {
  result = await harness.run(prompt, { timeZone: 'UTC' })
} finally {
  await harness.close()
}
console.log(JSON.stringify(result))
