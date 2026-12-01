// 只调用实际构建SDK与发布CLI，所有模型和委派均由运行时执行
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const [build, workspace, endpoint, patch, mode, identity] = process.argv.slice(2)
const { DeepSeekHarness } = await import(pathToFileURL(resolve(build, 'packages/sdk/client/lib/index.js')).href)
const harness = new DeepSeekHarness({
  dshBin: resolve(build, 'apps/cli/lib/bin.js'), profile: 'sdk-minimal', patches: [patch],
  cwd: workspace, processCwd: workspace, dshHome: resolve(workspace, '.dsh'),
  provider: 'deepseek-official', model: 'deepseek-v4-flash',
  env: { ...process.env, DEEPSEEK_BASE_URL: endpoint, DEEPSEEK_API_KEY: 'parity-fixture' },
  initializeTimeoutMs: 15000, requestTimeoutMs: 20000,
})
const notifications = []
let session, result, waited
try {
  await harness.start()
  const subscription = harness.client.subscribeSessionTree(identity ?? 'parity-root-015')
  const collecting = (async () => {
    for await (const notification of subscription) notifications.push(notification)
  })()
  collecting.catch(() => {})
  session = mode === 'restore' ? await harness.resumeSession(identity) : harness.session(identity ?? 'parity-root-015')
  if (mode === 'restore') {
    console.log(JSON.stringify({ kind: 'resumed', sessionId: session.id }))
    const { createInterface } = await import('node:readline')
    const input = createInterface({ input: process.stdin })
    const [command] = await Promise.race([
      new Promise((done) => input.once('line', (line) => done([line]))),
      new Promise((_, reject) => setTimeout(() => reject(new Error('恢复屏障未收到显式继续')), 15000).unref()),
    ])
    input.close()
    if (JSON.parse(command).action !== 'continue') throw new Error('无效恢复指令')
  }
  result = await session.run(mode === 'restore' ? '冷恢复后继续worker同一子会话015' : '创建worker并完成后继续同一子会话015', { timeZone: 'UTC' })
  waited = await harness.client.request('session/wait', { sessionId: session.id })
  subscription.close()
  await collecting.catch(() => {})
} finally {
  await harness.close()
}
console.log(JSON.stringify({ sessionId: session.id, result, waited, notifications }))
