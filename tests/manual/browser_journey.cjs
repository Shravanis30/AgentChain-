const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const out = process.cwd() + '/docs/test-evidence';
const base = 'http://localhost:3001';
const api = 'http://localhost:8002';
const email = 'agentchain-browser-' + Date.now() + '@example.com';
const password = 'BrowserTestOnly-' + Date.now();
(async () => {
  const browser = await chromium.launch({ channel:'chrome', headless:true });
  const session = await browser.newContext({ viewport:{width:1440,height:900} });
  const page = await session.newPage();
  page.on('pageerror', e => console.log('JS_ERROR',e.message.slice(0,220)));
  page.on('console', m=>{ if(m.type()==='error')console.log('CONSOLE',m.text().slice(0,200)) });
  page.on('requestfailed',r=>{if(r.failure()?.errorText!=='net::ERR_ABORTED')console.log('NETWORK',new URL(r.url()).origin+new URL(r.url()).pathname,r.failure()?.errorText)});
  page.on('response', r=>{if(r.url().startsWith('http://localhost:800')&&r.request().method()!=='OPTIONS')console.log('API',r.request().method(),new URL(r.url()).pathname,r.status())});
  const go = (route) => page.goto(base+route,{waitUntil:'domcontentloaded',timeout:90000});
  try {
    await go('/register');
    await page.getByRole('button',{name:'Create Account',exact:true}).waitFor({timeout:45000});
    await page.locator('input[type=text]').fill('AgentChain Browser Test');
    await page.locator('input[type=email]').fill(email);
    await page.locator('input[type=password]').fill(password);
    const registered = page.waitForResponse(r=>r.url().endsWith('/auth/register') && r.request().method()==='POST',{timeout:35000});
    await page.getByRole('button',{name:'Create Account',exact:true}).click({timeout:35000});
    const registration = await registered;
    assert.equal(registration.url().startsWith(api),true,'browser fixture API');
    assert.equal(registration.status(),200);
    await page.waitForURL('**/dashboard',{timeout:90000});
    console.log('PASS browser registration and dashboard redirect');
    await session.clearCookies();
    // Fresh page context avoids relying on the registration session for login.
    const loginContext = await browser.newContext();
    const login = await loginContext.newPage();
    await login.goto(base+'/login',{waitUntil:'domcontentloaded',timeout:90000});
    await login.getByRole('button',{name:/Sign In|Log In/i}).last().waitFor({timeout:35000});
    await login.locator('input[type=email]').fill(email);
    await login.locator('input[type=password]').fill(password);
    const loginResponse = login.waitForResponse(r=>r.url().endsWith('/auth/login')&&r.request().method()==='POST');
    await login.locator('form button[type=submit]').click();
    assert.equal((await loginResponse).status(),200);
    await login.waitForURL('**/dashboard',{timeout:90000});
    await loginContext.close();
    console.log('PASS browser email login');
    const {access_token} = await registration.json();
    const headers = {Authorization:'Bearer '+access_token};
    async function request(method, path, data) {
      const response = await session.request.fetch(api+path,{method,headers,data});
      const json = await response.json();
      console.log('SETUP',method,path,response.status(),json.agent_id ?? json.new_status ?? json.status ?? json.detail ?? '');
      assert.ok(response.ok(),JSON.stringify(json));
      return json;
    }
    await go('/dashboard/agents/new');
    const agentName = 'QA Documentation Agent ' + Date.now();
    await page.getByRole('heading',{name:'Create New AI Agent'}).waitFor();
    await page.getByPlaceholder('e.g. Solidity Sentinel Auditor').fill(agentName);
    await page.getByPlaceholder(/Describe what your AI agent does/).fill('Clearly labeled browser workflow test fixture.');
    await page.locator('textarea').last().fill('Draft and review clear setup documentation.');
    const create = page.waitForResponse(r=>r.url().endsWith('/api/v1/agents')&&r.request().method()==='POST');
    await page.getByRole('button',{name:'Create Agent & Proceed to Validation'}).click();
    const created = await create;
    assert.equal(created.status(),200);
    const {agent_id} = await created.json();
    console.log('PASS browser agent creation',agent_id);
    await request('POST','/api/v1/agents/'+agent_id+'/validate');
    await request('POST','/api/v1/agents/'+agent_id+'/publish');
    await go('/marketplace');
    const card=page.getByText(agentName,{exact:true});
    await card.waitFor({timeout:25000});
    await page.screenshot({path:out+'/final-marketplace.png'});
    await card.click();
    await page.waitForURL('**/agents/'+agent_id,{timeout:90000});
    await page.getByPlaceholder(/Ask QA Documentation Agent/).fill('Write a short installation guide for the sample project.');
    const submitted = page.waitForResponse(r=>r.url().endsWith('/tasks/submit')&&r.request().method()==='POST');
    await page.getByRole('button',{name:'Test Run',exact:true}).click();
    const submission = await submitted;
    assert.equal(submission.status(),200);
    const {task_id} = await submission.json();
    const early = await request('GET','/api/v1/tasks/'+task_id);
    assert.ok(['QUEUED','EXECUTING'].includes(early.status), early.status);
    await page.reload({waitUntil:'domcontentloaded'});
    console.log('PASS refresh during execution',early.status);
    const resultText = page.getByRole('status').filter({hasText:'[Deterministic test provider]'});
    await resultText.waitFor({timeout:25000});
    const detail = await request('GET','/api/v1/tasks/'+task_id);
    assert.equal(detail.status,'COMPLETED');
    assert.deepEqual(detail.steps.map(s=>s.status),['COMPLETED','COMPLETED','COMPLETED']);
    assert.match(detail.steps[0].output_result,/dependency output: none/);
    assert.match(detail.steps[1].output_result,/dependency output: present/);
    assert.match(detail.steps[2].output_result,/dependency output: present/);
    console.log('TASK',task_id,detail.status,detail.steps.map(s=>s.status).join(','),detail.proof_of_task_hash);
    await page.reload({waitUntil:'domcontentloaded',timeout:90000});
    await resultText.waitFor({timeout:25000});
    await page.getByRole('heading',{name:'Execution Steps'}).scrollIntoViewIfNeeded();
    await page.getByText('Technical Implementation & Computation · COMPLETED',{exact:true}).click();
    await page.screenshot({path:out+'/final-playground-persisted.png'});
    await go('/dashboard/tasks?task='+task_id);
    await page.getByRole('heading',{name:'Task History'}).waitFor();
    await page.getByText('Execution proof '+detail.proof_of_task_hash,{exact:true}).waitFor();
    await page.screenshot({path:out+'/final-task-history.png'});
    const account = await request('GET','/api/v1/auth/me');
    assert.equal(account.full_name,'AgentChain Browser Test');
    await go('/dashboard/settings');
    const profile = page.getByRole('heading',{name:/profile/i}).first();
    await profile.waitFor();
    const input = page.locator('form input[type=text]').first();
    await input.fill('AgentChain Browser Verified');
    const save = page.waitForResponse(r=>r.url().includes('/auth/me')&&r.request().method()!=='GET');
    await page.locator('form button[type=submit]').first().click();
    assert.equal((await save).status(),200);
    await page.reload({waitUntil:'domcontentloaded'});
    await input.waitFor();
    assert.equal(await input.inputValue(), 'AgentChain Browser Verified');
    console.log('PASS profile save and reload');
    if (process.env.BROWSER_QA_DOCKER === '1') {
      await go('/dashboard/deploy');
      await page.getByRole('button', { name: 'Existing Agent', exact: true }).click();
      await page.locator('form select').selectOption(agent_id);
      const deployment = page.waitForResponse(r => r.url().endsWith('/api/v1/workspaces') && r.request().method() === 'POST');
      await page.getByRole('button', { name: 'Launch Workspace Container' }).click();
      const deployed = await deployment;
      assert.equal(deployed.status(), 201, await deployed.text());
      const workspace = await deployed.json();
      try {
        assert.equal(workspace.status, 'RUNNING');
        assert.ok(workspace.docker_container_id);
        await go('/dashboard/workspaces');
        const row = page.getByRole('row').filter({ hasText: agentName });
        await row.getByText('RUNNING', { exact: true }).waitFor();
        const logs = await request('GET', '/api/v1/workspaces/' + workspace.id + '/logs');
        assert.match(logs.logs, /AgentChain Runtime/);
        await page.screenshot({ path: out + '/final-workspace-running.png' });
        const stop = page.waitForResponse(r => r.url().endsWith('/workspaces/' + workspace.id + '/stop') && r.request().method() === 'POST');
        await row.getByRole('button', { name: 'Stop', exact: true }).click();
        assert.equal((await stop).status(), 200);
        await row.getByText('STOPPED', { exact: true }).waitFor();
        assert.equal((await request('GET', '/api/v1/workspaces/' + workspace.id)).status, 'STOPPED');
        await page.screenshot({ path: out + '/final-workspace-stopped.png' });
        console.log('PASS browser Docker workspace launch, logs and stop');
      } finally {
        const remaining = await request('GET', '/api/v1/workspaces/' + workspace.id);
        if (remaining.status === 'RUNNING') {
          await request('POST', '/api/v1/workspaces/' + workspace.id + '/stop');
        }
      }
    }
    for (const route of ['/dashboard','/dashboard/tasks','/dashboard/workspaces','/dashboard/rent','/dashboard/deploy','/dashboard/settings','/dashboard/settings/connected-accounts','/dashboard/billing','/dashboard/wallet','/dashboard/agents/'+agent_id+'/publish','/admin','/admin/moderation','/admin/users','/admin/system','/admin/revenue','/admin/workspaces','/admin/disputes']) {
      try {
        const response = await go(route);
        await page.waitForFunction(()=>document.querySelector('h1,h2')?.textContent?.trim(),{},{timeout:12000});
        console.log('ROUTE',route,response.status(),new URL(page.url()).pathname,(await page.locator('h1,h2').first().innerText()).trim());
      } catch(err) {console.log('ROUTE_ERROR',route,err.message.split('\n')[0]);}
    }
    await go('/dashboard/wallet');
    await page.getByRole('heading',{name:'Wallet & Payouts'}).waitFor();
    await page.getByText('No task escrow transactions.',{exact:true}).waitFor();
    await page.screenshot({path:out+'/final-wallet-empty.png'});
    const denied = await session.request.get(api+'/api/v1/admin/users',{headers});
    assert.equal(denied.status(),403);
    const logout = page.waitForResponse(r=>r.url().endsWith('/auth/logout') && r.request().method()==='POST');
    await page.getByRole('button',{name:'Logout'}).click();
    assert.equal((await logout).status(),200);
    await page.waitForURL('**/login');
    await go('/dashboard');
    await page.waitForURL('**/login');
    console.log('PASS logout and protected route restriction');
    if (process.env.BROWSER_QA_ADMIN_FILE) {
      const admin = JSON.parse(readFileSync(process.env.BROWSER_QA_ADMIN_FILE));
      const adminContext = await browser.newContext({viewport:{width:1440,height:900}});
      const adminPage = await adminContext.newPage();
      await adminPage.goto(base+'/login');
      await adminPage.getByRole('button',{name:'Sign In',exact:true}).waitFor();
      await adminPage.locator('input[type=email]').fill(admin.email);
      await adminPage.locator('input[type=password]').fill(admin.password);
      await adminPage.getByRole('button',{name:'Sign In',exact:true}).click();
      await adminPage.waitForURL('**/admin');
      await adminPage.getByRole('link',{name:/User Management/}).first().waitFor({timeout:15000});
      const users = adminPage.waitForResponse(r=>r.url().includes('/api/v1/admin/users')&&r.request().method()==='GET');
      await adminPage.getByRole('link',{name:/User Management/}).first().click();
      assert.equal((await users).status(),200);
      await adminPage.getByText('User Management',{exact:true}).last().waitFor();
      await adminPage.screenshot({path:out+'/final-admin-users.png'});
      await adminContext.close();
      console.log('PASS admin sign-in and privileged listing');
    }
  } catch (error) { console.log('BROWSER STATE',page.url(),(await page.locator('body').innerText()).slice(-2400)); throw error; } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
