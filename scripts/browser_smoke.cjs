// Browser checks run exclusively against the local mock behind the WebView.
const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('../.local/node_modules/playwright-core');

const base = 'http://127.0.0.1:3301';
const account = '9000000008';
const screenshot = (name) => path.join('.local', name + '.png');

async function run() {
  const cfg = await (await fetch(base + '/stand/config')).json();
  assert.equal(cfg.mock, true, 'Refusing to run UI actions unless the mock is active');
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
  try {
    const page = await browser.newPage({ viewport: { width: 360, height: 800 } });
    page.setDefaultTimeout(9000);
    const check = { confirmCalls: 0, serviceChecks: 0, handoffCalls: 0, paymentLinks: 0 };
    page.on('request', (r) => {
      if (r.url().endsWith('/stand/services/check')) check.serviceChecks++;
      if (r.url().endsWith('/stand/services/confirm')) check.confirmCalls++;
      if (r.url().endsWith('/stand/handoff')) check.handoffCalls++;
      if (r.url().endsWith('/stand/payment/link')) check.paymentLinks++;
      if (r.url().endsWith('/sms') || /\/payment\/.*\/pay/.test(r.url())) throw new Error('Forbidden endpoint');
    });
    async function login(number, reset = false) {
      await page.goto(base);
      await page.getByLabel('Тестовый абонент').selectOption(number);
      await page.getByRole('button', { name: 'Войти' }).click();
      await page.getByRole('button', { name: 'Меню абонента' }).waitFor();
      if (reset) {
        await page.getByRole('button', { name: 'Меню абонента' }).click();
        await page.getByRole('button', { name: /Вернуть данные/ }).click();
        await page.locator('.sheet').waitFor({ state: 'hidden' });
      }
      await page.getByRole('button', { name: 'Поддержка' }).click();
      await page.getByText('Чат с ассистентом').click();
    }
    const send = async (text) => {
      await page.getByPlaceholder('Задайте свой вопрос').fill(text);
      await page.getByRole('button', { name: 'Отправить' }).click();
    };
    const fits = async () => assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await login(account, true);
    await send('Какой у меня тариф?');
    await page.getByText('Ваш тариф и остатки').waitFor();
    await fits();
    await send('Подключите пакет на 3 ГБ');
    await page.getByText('230 ₽, разово', { exact: true }).waitFor();
    assert.equal(check.serviceChecks, 0);
    assert.equal(check.confirmCalls, 0);
    await page.getByRole('button', { name: 'Подключить «Пакет интернета 3 ГБ»' }).click();
    const sheet = page.locator('.sheet');
    await sheet.getByRole('button', { name: 'Подключить', exact: true }).waitFor();
    assert.equal(check.serviceChecks, 0, 'Showing the dialog must not send a code');
    await sheet.getByRole('button', { name: 'Подключить', exact: true }).click();
    await page.getByText('Введите код из SMS').waitFor();
    assert.equal(check.serviceChecks, 1);
    assert.equal(check.confirmCalls, 0);
    await fits();
    await page.screenshot({path:screenshot('sms-360')});
    const popup = page.waitForEvent('popup');
    await sheet.getByRole('link', { name: 'телефон абонента' }).click();
    const phone = await popup;
    const inbox = phone.locator('#messages');
    await phone.getByText(/Код подтверждения/).waitFor({ timeout: 9000 });
    const code = (await inbox.innerText()).match(/\b\d{6}\b/)[0];
    await phone.close();
    const input = sheet.locator('input');
    const bad = code === '000000' ? '000001' : '000000';
    await input.fill(bad);
    await sheet.getByRole('button', { name: 'Подтвердить' }).click();
    await sheet.getByText('Неверный код.').waitFor();
    await input.fill(code);
    await sheet.getByRole('button', { name: 'Подтвердить' }).click();
    await page.getByText(/Услуга подключена/).waitFor();
    assert.equal(check.confirmCalls, 2);
    await send('Какой баланс?');
    await page.locator('.kv-row').getByText('410 ₽', { exact: true }).waitFor();

    await page.setViewportSize({ width: 430, height: 850 });
    await send('Отключите роуминг');
    await page.getByRole('button', { name: 'Отключить «Роуминг»' }).click();
    await sheet.getByRole('button', { name: 'Отключить', exact: true }).click();
    await page.getByText('Введите код из SMS').waitFor();
    assert.equal(check.serviceChecks, 2);
    assert.equal(check.confirmCalls, 2, 'Showing the dialog must not confirm an action');
    const secondPopup = page.waitForEvent('popup');
    await sheet.getByRole('link', { name: 'телефон абонента' }).click();
    const secondPhone = await secondPopup;
    await secondPhone.getByText(/Код подтверждения/).waitFor({ timeout: 9000 });
    const secondCode = (await secondPhone.locator('#messages').innerText()).match(/\b\d{6}\b/)[0];
    await secondPhone.close();
    await input.fill(secondCode);
    await sheet.getByRole('button', { name: 'Подтвердить' }).click();
    await page.getByText(/Услуга отключена/).waitFor();
    assert.equal(check.confirmCalls, 3);
    await send('Не работает интернет');
    await page.getByRole('button', { name: 'Не помогло' }).waitFor();
    await fits();
    await page.screenshot({path:screenshot('apn-430')});
    await page.getByRole('button', { name: 'Не помогло' }).click();
    await page.getByText(/Номер обращения/).waitFor();
    assert.equal(check.handoffCalls, 1);
    await page.getByRole('button', { name: 'Назад' }).click();
    await page.getByRole('button', { name: 'Главная' }).click();
    await page.getByRole('button', { name: 'Меню абонента' }).click();
    await page.getByRole('button', { name: /Сменить абонента/ }).click();
    await login('9000000003', true);
    await send('Не работает интернет');
    await page.getByRole('button', { name: 'Пополнить на 193,01 ₽' }).click();
    assert.equal(check.paymentLinks, 0);
    await page.getByRole('button', { name: 'Продолжить' }).click();
    await page.getByRole('link', { name: 'Перейти к оплате' }).waitFor();
    const payPopup = page.waitForEvent('popup');
    await page.getByRole('link', { name: 'Перейти к оплате' }).click();
    const pay = await payPopup;
    await pay.getByText(/Демонстрационная сумма: 193.01 ₽/).waitFor();
    await pay.close();
    assert.equal(check.paymentLinks, 1);
    console.log(JSON.stringify({ widths: [360,430], ...check }));
  } finally { await browser.close(); }
}

run().catch((e) => { console.error(e.message); process.exitCode = 1; });
