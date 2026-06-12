const { test } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

// =====================================================================
// ⚙️ 运行配置区域 (支持环境变量覆盖，无需手动修改代码)
// 
// 优先级: 环境变量 > 下方默认值
// 直接运行时使用下方默认值，通过 download.py 启动时自动注入环境变量
// =====================================================================

// 预设状态组 / Status presets
const STATUS_PRESETS = {
  // 未完结（不含 Return / Cancelled）
  unfinished: [
    '5-Draft', '6-Complaint Transfer', '10-Open', '20-Assigned To Technician', 
    '30-SWAP Waiting for Approval', '35-SWAP Approved', '36-SWAP DisApproved',
    '40-Checked for SWAP', '45-SWAPPED', '46-Refund Wait Approve',
    '50-Refund Approve', '60-Refunded', '90-Repair Completed',
    '95-Non Repairable', '96-Re-open'
  ],
  // 全部状态（不筛选）
  all: [],
  // 仅已完成
  completed: ['100-Return'],
  // 仅取消
  cancelled: ['110-Cancelled'],
};

const loadEnvFile = () => {
  const envPath = path.join(__dirname, '.env');
  if (!fs.existsSync(envPath)) return;
  for (const rawLine of fs.readFileSync(envPath, 'utf8').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#') || !line.includes('=')) continue;
    const [rawKey, ...rest] = line.split('=');
    const key = rawKey.trim();
    const value = rest.join('=').trim().replace(/^['"]|['"]$/g, '');
    if (key && process.env[key] === undefined) process.env[key] = value;
  }
};

loadEnvFile();

const escapeRegExp = (text) => String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const env = process.env;

// Read configuration from environment variables. Keep real credentials in .env only.

const CONFIG = {
  CRM_LOGIN_URL: env.CRM_LOGIN_URL || 'https://your-crm.example.com/#/dashboard',
  SERVICE_REPORT_ROUTE: env.CRM_SERVICE_REPORT_ROUTE || '/repairCenter/jsReportMgt/serviceReport',
  COUNTRY_SEARCH: env.CRM_COUNTRY_SEARCH || 'ID',
  COUNTRY_OPTION: env.CRM_COUNTRY_OPTION || 'KE-Kenya',
  SHOP_CODE_PREFIX: env.SHOP_CODE_PREFIX || 'IDSI',

  // 1. 店铺配置 (DL_SHOP_CODE 为空则不筛选店铺 = 全部店铺)
  SHOP_CODE: env.DL_SHOP_CODE !== undefined ? env.DL_SHOP_CODE : '', 
  SHOP_ALIAS: env.DL_SHOP_ALIAS !== undefined ? env.DL_SHOP_ALIAS : `${env.COUNTRY_NAME || 'Country'}-all-shops`,

  // 2. 订单状态 (DL_STATUS_PRESET 可选: unfinished / all / completed / cancelled)
  DOCUMENT_STATUS: env.DL_STATUS_PRESET 
    ? (STATUS_PRESETS[env.DL_STATUS_PRESET] || STATUS_PRESETS.unfinished)
    : STATUS_PRESETS.all,
  STATUS_ALIAS: env.DL_STATUS_ALIAS !== undefined ? env.DL_STATUS_ALIAS : 'all-status',

  // 3. Warranty Status: 'Under Warranty' / 'Out Warranty' / '' (不限)
  WARRANTY_STATUS: env.DL_WARRANTY !== undefined ? env.DL_WARRANTY : '',

  // 4. Is Shortage: 'Yes' / 'No' / '' (不限)
  IS_SHORTAGE: env.DL_SHORTAGE !== undefined ? env.DL_SHORTAGE : '',

  // 5. 筛选过去几天的日期 (支持分段下载)
  START_DAYS_AGO: env.DL_START_DAYS !== undefined 
    ? parseInt(env.DL_START_DAYS, 10) 
    : (env.DL_DAYS ? parseInt(env.DL_DAYS, 10) : 3),
    
  END_DAYS_AGO: env.DL_END_DAYS !== undefined 
    ? parseInt(env.DL_END_DAYS, 10) 
    : 0,

  // 6. Export status polling attempts. Default keeps production behavior;
  // smoke runs can lower this via DL_EXPORT_MAX_POLLS.
  EXPORT_MAX_POLLS: env.DL_EXPORT_MAX_POLLS
    ? parseInt(env.DL_EXPORT_MAX_POLLS, 10)
    : 600,
  EXPORT_POLL_INTERVAL_MS: env.DL_EXPORT_POLL_INTERVAL_MS
    ? parseInt(env.DL_EXPORT_POLL_INTERVAL_MS, 10)
    : 3000,
  SEARCH_TIMEOUT_MS: env.DL_SEARCH_TIMEOUT_MS
    ? parseInt(env.DL_SEARCH_TIMEOUT_MS, 10)
    : 180000,
  DOWNLOAD_TIMEOUT_MS: env.DL_DOWNLOAD_TIMEOUT_MS
    ? parseInt(env.DL_DOWNLOAD_TIMEOUT_MS, 10)
    : 300000,
  SEARCH_ONLY: env.DL_SEARCH_ONLY === '1' || env.DL_SMOKE_SEARCH_ONLY === '1'
};

// 解析多段下载配置 (JSON 数组，每个元素 {start, end, index})
// 如果没有 DL_CHUNKS，则用单段配置
const CHUNKS = env.DL_CHUNKS 
  ? JSON.parse(env.DL_CHUNKS) 
  : [{ start: CONFIG.START_DAYS_AGO, end: CONFIG.END_DAYS_AGO, index: '' }];

// =====================================================================

// 辅助函数：自动计算日期的字符串
const getFormattedDate = (daysAgo = 0) => {
  const date = new Date();
  date.setDate(date.getDate() - daysAgo);
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
};

console.log('--- [DEBUG] INJECTED CONFIG ---');
console.log(CONFIG);
console.log(`--- [DEBUG] CHUNKS: ${CHUNKS.length} 段 ---`);
console.log('-------------------------------');

// 辅助函数：根据配置动态生成中文文件名
const generateFileName = (shopContext, orderCount, chunkStart, chunkEnd, chunkIndex) => {
  let nameParts = [];
  let alias = shopContext || CONFIG.SHOP_ALIAS || '全部网点';
  alias = alias.replace(/[\\/:*?"<>| \[\]]/g, '-').trim();
  nameParts.push(alias);
  
  let timeAndStatus = `近期${chunkStart}天`;
  if (chunkStart !== chunkEnd && chunkEnd > 0) {
    timeAndStatus = `近期从${chunkStart}天到${chunkEnd}天`;
  }
  if (chunkIndex) timeAndStatus += chunkIndex;
  
  if (CONFIG.STATUS_ALIAS) timeAndStatus += `-${CONFIG.STATUS_ALIAS}`;
  nameParts.push(timeAndStatus);

  if (CONFIG.WARRANTY_STATUS === 'Under Warranty') nameParts.push('保内');
  else if (CONFIG.WARRANTY_STATUS === 'Out Warranty') nameParts.push('保外');

  if (CONFIG.IS_SHORTAGE === 'Yes') nameParts.push('缺料');
  else if (CONFIG.IS_SHORTAGE === 'No') nameParts.push('不缺料');

  if (orderCount) nameParts.push(`${orderCount}单`);

  const now = new Date();
  const timeStr = String(now.getHours()).padStart(2, '0') + 
                  String(now.getMinutes()).padStart(2, '0') + 
                  String(now.getSeconds()).padStart(2, '0');
  nameParts.push(`${getFormattedDate(0)}_${timeStr}`);

  return `${nameParts.join('-')}.xlsx`;
};

const DOWNLOAD_DIR = path.join(__dirname, 'downloads');
const STATUS_PATH = path.join(DOWNLOAD_DIR, 'crm_download_status.json');
const runStatus = {
  state: 'running',
  started_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  config: {
    country_option: CONFIG.COUNTRY_OPTION,
    shop_alias: CONFIG.SHOP_ALIAS,
    status_alias: CONFIG.STATUS_ALIAS,
    start_days_ago: CONFIG.START_DAYS_AGO,
    end_days_ago: CONFIG.END_DAYS_AGO,
    search_only: CONFIG.SEARCH_ONLY
  },
  chunks: []
};

const writeStatus = (patch = {}) => {
  fs.mkdirSync(DOWNLOAD_DIR, { recursive: true });
  Object.assign(runStatus, patch, { updated_at: new Date().toISOString() });
  fs.writeFileSync(STATUS_PATH, JSON.stringify(runStatus, null, 2), 'utf8');
};

const addChunkStatus = (record) => {
  runStatus.chunks.push({
    ...record,
    updated_at: new Date().toISOString()
  });
  writeStatus({ last_chunk: runStatus.chunks[runStatus.chunks.length - 1] });
};

const waitForLoadingToFinish = async (page, label, timeout = CONFIG.SEARCH_TIMEOUT_MS) => {
  await page.waitForTimeout(1000);
  const masks = await page.locator('.el-loading-mask').all();
  let sawLoading = false;
  for (const mask of masks) {
    if (await mask.isVisible().catch(() => false)) {
      sawLoading = true;
      console.log(`⏳ ${label}: detected loading mask; waiting...`);
      await mask.waitFor({ state: 'hidden', timeout }).catch(() => {
        console.log(`⚠️ ${label}: loading mask did not disappear within ${timeout}ms.`);
      });
      break;
    }
  }
  await page.waitForTimeout(sawLoading ? 1200 : 5000);
};

const getSearchTotal = async (page) => {
  const totals = page.locator('.el-pagination__total');
  const count = await totals.count();
  for (let i = 0; i < count; i++) {
    const total = totals.nth(i);
    if (!(await total.isVisible().catch(() => false))) continue;
    const text = (await total.innerText()).trim();
    const match = text.match(/\d+/);
    if (match) return { text, count: parseInt(match[0], 10) };
  }
  return { text: '', count: 0 };
};

const openDownloadTaskPanel = async (page, downloadIcon) => {
  for (const action of ['hover', 'click', 'hover']) {
    try {
      if (action === 'click') await downloadIcon.click({ force: true, timeout: 5000 });
      else await downloadIcon.hover({ timeout: 5000 });
      await page.waitForTimeout(1000);
      const visibleTaskRows = await page.locator('.el-popper:visible .el-table__row, .el-popover:visible .el-table__row, .el-dialog:visible .el-table__row, .el-drawer:visible .el-table__row').count();
      if (visibleTaskRows > 0) return true;
    } catch (err) {
      console.log(`⚠️ download panel ${action} failed: ${err.message}`);
    }
  }
  return false;
};

const taskRowLocator = (page) => page.locator(
  '.el-popper:visible .el-table__row, .el-popover:visible .el-table__row, .el-dialog:visible .el-table__row, .el-drawer:visible .el-table__row'
);

const visibleTaskSnapshot = async (page) => {
  const rows = taskRowLocator(page);
  const count = await rows.count();
  const snapshot = [];
  for (let i = 0; i < count; i++) {
    const row = rows.nth(i);
    if (!(await row.isVisible().catch(() => false))) continue;
    const text = (await row.innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
    if (text) snapshot.push({ index: i, text });
  }
  return snapshot;
};

const taskLooksLikeServiceReport = (text) => /Job_Sheet_Wide_Report\.Export/i.test(text || '');

const findFinishedTaskRow = async (page, allowedTaskTexts = null) => {
  const rows = taskRowLocator(page);
  const count = await rows.count();
  for (let i = 0; i < count; i++) {
    const row = rows.nth(i);
    if (!(await row.isVisible().catch(() => false))) continue;
    const text = (await row.innerText().catch(() => '')).replace(/\s+/g, ' ').trim();
    if (allowedTaskTexts && !allowedTaskTexts.has(serviceReportTaskKey(text))) continue;
    if (taskLooksLikeServiceReport(text) && /Finished|Success|Completed/i.test(text)) return { row, text };
  }
  return null;
};

const serviceReportTaskKey = (text) => {
  const value = String(text || '').replace(/\s+/g, ' ').trim();
  const match = value.match(/Job_Sheet_Wide_Report\.Export\s+\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}/i);
  return match ? match[0] : value;
};

const clickTaskDownload = async (task) => {
  const row = task.row;
  const iconButton = row.locator('.el-icon-download, svg, i').last();
  if (await iconButton.isVisible().catch(() => false)) {
    await iconButton.click({ force: true });
    return;
  }
  const textButton = row.getByRole('button', { name: /Download|Finished|下载/i }).first();
  if (await textButton.isVisible().catch(() => false)) {
    await textButton.click({ force: true });
    return;
  }
  const anyButton = row.locator('button, .el-button').last();
  await anyButton.click({ force: true });
};

const navigateToServiceReport = async (page) => {
  const targetUrl = new URL(CONFIG.CRM_LOGIN_URL);
  targetUrl.hash = `#${CONFIG.SERVICE_REPORT_ROUTE}`;
  console.log(`🖱️ 3. 进入 Service Report / Navigating: ${targetUrl.href}`);
  writeStatus({ stage: 'navigate_service_report', service_report_url: targetUrl.href });

  await page.goto(targetUrl.href, { waitUntil: 'domcontentloaded', timeout: 90000 });
  await page.waitForTimeout(2500);

  const hasSearchButton = await page.getByRole('button', { name: 'Search', exact: true }).isVisible({ timeout: 10000 }).catch(() => false);
  if (hasSearchButton) {
    console.log('✅ Service Report route loaded directly.');
    return;
  }

  console.log('↩️ Direct route did not expose Search; falling back to menu click.');
  await page.getByText('Service Report').last().click();
  await page.getByRole('button', { name: 'Search', exact: true }).waitFor({ state: 'visible', timeout: 60000 });
};

test('自动下载Service Report测试(终极完善版)', async ({ page }) => {
  // 多段下载可能需要很长时间，设置 30 分钟超时
  test.setTimeout(1800000); 

  writeStatus({ state: 'running', stage: 'start' });
  console.log('🚀 1. 开始执行自动化脚本 / Starting automation script...');

  // ========== 登录 (只需一次) ==========
  await page.goto(CONFIG.CRM_LOGIN_URL, { waitUntil: 'domcontentloaded' });
  if (process.env.DL_MANUAL_LOGIN === '1') {
    console.log('🧑‍💻 Manual login mode: please finish CRM login in the opened browser window.');
  } else {
    const loginId = process.env.CRM_LOGIN_ID || '';
    const loginPassword = process.env.CRM_LOGIN_PASSWORD || '';
    if (!loginId || !loginPassword) {
      throw new Error('CRM_LOGIN_ID and CRM_LOGIN_PASSWORD must be set in .env or environment variables.');
    }
    await page.getByRole('textbox', { name: 'Phone/Email/ID' }).fill(loginId);
    await page.getByRole('textbox', { name: 'Password' }).fill(loginPassword);
    await page.locator('.el-checkbox__inner').first().click();
    await page.getByRole('button', { name: 'Login' }).click();
  }

  console.log('⏳ 2. 等待登录跳转 / Waiting for login redirect...');
  writeStatus({ stage: 'login_wait' });
  const loginTimeout = process.env.DL_MANUAL_LOGIN === '1' ? 300000 : 60000;
  await page.waitForURL('**/*token=*', { timeout: loginTimeout }); 
  await page.waitForSelector('.avatar-wrapper', { state: 'visible', timeout: 60000 });
  await page.waitForTimeout(1500); 

  await navigateToServiceReport(page);

  // ========== 填写固定筛选条件 (只需一次) ==========
  const countryInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Country$/ }) }).locator('input').first();
  if (await countryInput.isVisible({ timeout: 5000 }).catch(() => false)) {
    console.log(`🌍 填写 Country: ${CONFIG.COUNTRY_OPTION}...`);
    await countryInput.click();
    await countryInput.fill(CONFIG.COUNTRY_SEARCH);
    await page.locator('.el-select-dropdown__item').filter({ hasText: new RegExp(`^${escapeRegExp(CONFIG.COUNTRY_OPTION)}$`) }).click();
  } else {
    console.log('🌍 Country filter not visible; using account default country scope.');
  }

  let selectedShops = [];
  if (CONFIG.SHOP_CODE === '#DYN_OSRP#') {
    console.log(`🏨 动态检索 ${CONFIG.SHOP_CODE_PREFIX} 前缀的全部 OSRP 店铺...`);
    const shopInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Shop Code$/ }) }).locator('input').first();
    await shopInput.click();
    await shopInput.fill('osrp'); 
    await page.waitForTimeout(2000); 

    const allOptions = page.locator('.el-select-dropdown__item:visible');
    const count = await allOptions.count();
    for (let i = 0; i < count; i++) {
        const text = await allOptions.nth(i).innerText();
        const textUpper = text.toUpperCase();
        if (textUpper.includes(CONFIG.SHOP_CODE_PREFIX.toUpperCase()) && !textUpper.includes('SUNKING')) {
            selectedShops.push(text);
        }
    }
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
    console.log(`✅ 共找到 ${selectedShops.length} 家 ${CONFIG.SHOP_CODE_PREFIX} OSRP 店铺: `, selectedShops);
  } else if (CONFIG.SHOP_CODE) {
    selectedShops.push(CONFIG.SHOP_CODE);
  } else {
    selectedShops.push('');
  }

  if (CONFIG.DOCUMENT_STATUS.length > 0) {
    console.log(`📄 选择 ${CONFIG.DOCUMENT_STATUS.length} 个状态...`);
    const statusInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Document Status$/ }) }).locator('input').first();
    await statusInput.click();
    await page.waitForTimeout(500); 
    for (const status of CONFIG.DOCUMENT_STATUS) {
      await page.locator('.el-select-dropdown__item').filter({ hasText: new RegExp(`^${status}$`) }).click();
    }
    await page.keyboard.press('Escape'); 
    await page.waitForTimeout(300); 
  }

  if (CONFIG.WARRANTY_STATUS) {
    const warrantyInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Warranty Status$/ }) }).locator('input').first();
    await warrantyInput.click();
    await page.waitForTimeout(500);
    await page.locator('.el-select-dropdown__item').filter({ hasText: new RegExp(`^${CONFIG.WARRANTY_STATUS}$`) }).click();
  }

  if (CONFIG.IS_SHORTAGE) {
    const shortageInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Is Shortage$/ }) }).locator('input').first();
    await shortageInput.click();
    await page.waitForTimeout(500);
    await page.locator('.el-select-dropdown__item').filter({ hasText: new RegExp(`^${CONFIG.IS_SHORTAGE}$`) }).click();
  }

  // ========== 循环每个店铺, 循环每个时间分段 ==========
  const downloadIcon = page.locator('svg.cloudDownNew'); 
  const safeZone = page.getByText('Dashboard', { exact: true }).first(); 

  for (const currentShop of selectedShops) {
    if (currentShop) {
        // Use ID for precise search to avoid missing long names
        const currentShopId = currentShop.includes('-') ? currentShop.split('-')[0].trim() : currentShop;
        console.log(`\n🏡 正在切换店铺: ${currentShop} (检索代码: ${currentShopId})`);
        
        const shopInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Shop Code$/ }) }).locator('input').first();
        await shopInput.click();
        await shopInput.fill('');
        await page.waitForTimeout(500);
        await shopInput.fill(currentShopId); 
        
        try {
            await page.waitForSelector('.el-select-dropdown__item:visible', { timeout: 8000 });
        } catch (e) {
            console.log(`⚠️ 等待店铺下拉列表超时`);
        }
        await page.waitForTimeout(1000); 
        
        const allOptions = page.locator('.el-select-dropdown__item:visible');
        const count = await allOptions.count();
        let fallbackIndex = -1;
        const kw = currentShopId.toLowerCase();
        
        for (let i = 0; i < count; i++) {
            const txt = await allOptions.nth(i).innerText();
            if (txt.toLowerCase().includes(kw)) {
                fallbackIndex = i;
                break;
            }
        }
        
        if (fallbackIndex !== -1) {
            await allOptions.nth(fallbackIndex).click();
            await page.waitForTimeout(500);
            console.log(`✅ 成功选中店铺`);
        } else {
            console.log(`❌ 未能在下拉列表中找到对应的准确门店, 取消本次选择`);
            await page.keyboard.press('Escape');
            await page.waitForTimeout(500);
            continue; // Skip chunks for this unfindable shop
        }
    } else {
        const shopInput = page.locator('.el-form-item').filter({ has: page.locator('label', { hasText: /^Shop Code$/ }) }).locator('input').first();
        await shopInput.click();
        await shopInput.fill('');
        await page.keyboard.press('Escape');
        await page.waitForTimeout(500);
    }

    for (let chunkIdx = 0; chunkIdx < CHUNKS.length; chunkIdx++) {
      const chunk = CHUNKS[chunkIdx];
      const chunkStart = chunk.start;
      const chunkEnd = chunk.end;
      const chunkIndex = chunk.index || '';
      
      console.log(`\n${'='.repeat(50)}`);
      let displayShop = currentShop || CONFIG.SHOP_ALIAS || '全部网点';
      console.log(`📦 [${displayShop}] - 分段 ${chunkIdx + 1}/${CHUNKS.length}: 过去 ${chunkStart} 天 → ${chunkEnd} 天 ${chunkIndex}`);
      console.log(`${'='.repeat(50)}`);
      const chunkRecordBase = {
        shop: displayShop,
        chunk_index: chunkIdx + 1,
        chunk_count: CHUNKS.length,
        start_days_ago: chunkStart,
        end_days_ago: chunkEnd
      };
      writeStatus({ stage: 'set_filters', current_chunk: chunkRecordBase });

    // 填写时间
    const startDateStr = getFormattedDate(chunkStart);
    const endDateStr = getFormattedDate(chunkEnd);
    
    const startTimeInput = page.getByPlaceholder('Start Time');
    await startTimeInput.click();
    await startTimeInput.fill('');
    await startTimeInput.fill(startDateStr);
    await startTimeInput.press('Enter');

    const endTimeInput = page.getByPlaceholder('End Time');
    await endTimeInput.click();
    await endTimeInput.fill('');
    await endTimeInput.fill(endDateStr);
    await endTimeInput.press('Enter');

    // 搜索
    console.log('🔍 Search...');
    writeStatus({ stage: 'searching', current_chunk: chunkRecordBase });
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await waitForLoadingToFinish(page, 'search');

    const totalResult = await getSearchTotal(page);
    const orderCountStr = String(totalResult.count || 0);
    console.log(`📊 结果: 【 ${totalResult.text || 'Total 0'} 】`);
    writeStatus({
      stage: 'search_complete',
      current_chunk: { ...chunkRecordBase, total_text: totalResult.text, total_count: totalResult.count }
    });

    if (orderCountStr === '0') {
      console.log(`⚠️ 结果为 0，跳过导出本分段...`);
      addChunkStatus({ ...chunkRecordBase, state: 'no_data', total_text: totalResult.text, total_count: 0 });
      // 短暂等待后继续下一段
      if (chunkIdx < CHUNKS.length - 1) {
        await page.waitForTimeout(1000);
      }
      continue;
    }

    if (CONFIG.SEARCH_ONLY) {
      console.log('🔎 SEARCH_ONLY enabled; skipping export after successful search.');
      addChunkStatus({ ...chunkRecordBase, state: 'search_only', total_text: totalResult.text, total_count: totalResult.count });
      continue;
    }

    // 导出
    console.log('📤 Export...');
    writeStatus({
      stage: 'export_request',
      current_chunk: { ...chunkRecordBase, total_text: totalResult.text, total_count: totalResult.count }
    });
    await openDownloadTaskPanel(page, downloadIcon);
    const beforeExportSnapshot = await visibleTaskSnapshot(page);
    const beforeExportKeys = new Set(beforeExportSnapshot.filter((item) => taskLooksLikeServiceReport(item.text)).map((item) => serviceReportTaskKey(item.text)));
    await page.getByRole('button', { name: 'Export' }).click();
    await page.getByRole('button', { name: 'OK' }).click();
    await waitForLoadingToFinish(page, 'export request', 60000);

    // 等待服务器生成并下载
    console.log('☁️ 等待服务器生成文件...');
    writeStatus({ stage: 'export_polling' });
    let isFinished = false;
    let lastTaskText = '';
    let trackedTaskKeys = new Set();
    for (let i = 1; i <= CONFIG.EXPORT_MAX_POLLS; i++) {
      const panelOpened = await openDownloadTaskPanel(page, downloadIcon);
      if (!panelOpened && i % 5 === 1) {
        console.log(`   👀 #${i} 下载任务面板暂未打开`);
      }

      const snapshot = await visibleTaskSnapshot(page);
      if (snapshot.length) {
        lastTaskText = snapshot.map((item) => item.text).join(' || ');
        snapshot
          .filter((item) => taskLooksLikeServiceReport(item.text))
          .forEach((item) => {
            const key = serviceReportTaskKey(item.text);
            if (!beforeExportKeys.has(key)) trackedTaskKeys.add(key);
          });
        if (i % 5 === 1) console.log(`   👀 #${i} 任务状态: ${lastTaskText}`);
        writeStatus({ stage: 'export_polling', export_poll: i, task_snapshot: snapshot, tracked_task_keys: Array.from(trackedTaskKeys) });
      }

      const finishedTask = trackedTaskKeys.size ? await findFinishedTaskRow(page, trackedTaskKeys) : null;
      if (finishedTask) {
          isFinished = true;
          console.log(`   ✅ Finished！下载中... ${finishedTask.text}`);
          
          await page.waitForTimeout(500); 
          const downloadPromise = page.waitForEvent('download', { timeout: CONFIG.DOWNLOAD_TIMEOUT_MS });
          await clickTaskDownload(finishedTask);
          
          const download = await downloadPromise;
          const dynamicName = generateFileName(currentShop, orderCountStr, chunkStart, chunkEnd, chunkIndex);
          const savePath = path.join(DOWNLOAD_DIR, dynamicName);
          await download.saveAs(savePath);
          
          console.log(`🎉 分段 ${chunkIdx + 1} 下载成功: ${dynamicName}`);
          addChunkStatus({
            ...chunkRecordBase,
            state: 'downloaded',
            total_text: totalResult.text,
            total_count: totalResult.count,
            task_text: finishedTask.text,
            file: savePath
          });
          break; 
      }

      await safeZone.hover();
      await page.waitForTimeout(CONFIG.EXPORT_POLL_INTERVAL_MS); 
    }

    if (!isFinished) {
      console.log(`⚠️ 分段 ${chunkIdx + 1} 超时，跳过此段继续下一段...`);
      addChunkStatus({
        ...chunkRecordBase,
        state: 'export_timeout',
        total_text: totalResult.text,
        total_count: totalResult.count,
        last_task_text: lastTaskText
      });
    }
    
    // 短暂等待后继续下一段
    if (chunkIdx < CHUNKS.length - 1) {
      await page.waitForTimeout(1000);
    }
  } // chunk loop
 } // shop loop

  console.log(`\n🏁 所有店铺和分段处理完毕！`);
  const hasDownload = runStatus.chunks.some((chunk) => chunk.state === 'downloaded');
  const hasExportFailure = runStatus.chunks.some((chunk) => chunk.state === 'export_timeout');
  const hasSearchOnly = runStatus.chunks.some((chunk) => chunk.state === 'search_only');
  const allNoData = runStatus.chunks.length > 0 && runStatus.chunks.every((chunk) => chunk.state === 'no_data');
  writeStatus({
    state: hasDownload ? 'downloaded' : hasExportFailure ? 'export_failed' : hasSearchOnly ? 'search_only' : allNoData ? 'no_data' : 'finished',
    stage: 'finished'
  });
});
