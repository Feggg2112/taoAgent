const assert = require('node:assert/strict')
const { chromium } = require('playwright-core')

const BASE_URL = (process.env.BASE_URL || 'http://127.0.0.1:8765').replace(/\/$/, '')

async function test() {
  const browser = await chromium.launch({ channel: 'chrome' })
  try {
    const p = await browser.newPage()
    p.setDefaultTimeout(4500)
    await p.goto(`${BASE_URL}/`)
    const upload = (buffer) =>
      p.setInputFiles('#file', { name: 'test.CSV', mimeType: 'text/csv', buffer })

    await upload(
      Buffer.from(
        '\ufeff编号,名称,金额,日期\r\n001,"甲,乙",12.3,2026-01-01\r\n002,丙,2,2026-02-01',
      ),
    )
    await p.waitForSelector('tbody td')
    assert.deepEqual(await p.locator('tbody tr:first-child td').allTextContents(), [
      '001',
      '甲,乙',
      '12.3',
      '2026-01-01',
    ])
    const fieldTypes = await p
      .locator('#fields button')
      .evaluateAll((els) => els.map((el) => el.dataset.fieldType))
    assert.deepEqual(fieldTypes, ['string', 'string', 'number', 'date'])

    await p.click('th:nth-child(3) button')
    await p.waitForFunction(() => document.querySelector('tbody td')?.textContent === '002')

    await upload(Buffer.from('名称,名称\n1,2'))
    await p.waitForSelector('#chat [role="alert"]')
    assert.match(await p.innerText('#chat'), /重复/)

    // GBK: 名称,金额 / 甲,10
    await upload(Buffer.from('c3fbb3c62cbdf0b6ee0abcd72c3130', 'hex'))
    await p.waitForSelector('tbody td')
    assert.equal(await p.innerText('tbody td'), '甲')
    const fieldNames = await p
      .locator('#fields button')
      .evaluateAll((els) => els.map((el) => el.dataset.fieldName))
    assert.deepEqual(fieldNames, ['名称', '金额'])

    await p.click('#clear')
    await p.click('#sample')
    await p.waitForSelector('tbody td')
    assert.equal(await p.locator('tbody tr').count(), 20)
    console.log('CSV and XLSX passed')
  } finally {
    await browser.close()
  }
}

test().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
