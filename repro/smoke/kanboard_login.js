// Kiểm tra nhanh: TestCafe 1.13 (bản tùy biến) + Chrome headless có đăng nhập được Kanboard không.
// Dùng đúng selector như utils-evo/login.js (nhánh APPNAME == 'kanboard').
import { Selector, ClientFunction } from 'testcafe';

const URL = process.env.KANBOARD_URL || 'http://localhost:8300/';
const getHref = ClientFunction(() => window.location.href);

fixture('Smoke: đăng nhập Kanboard qua TestCafe').page(URL);

test('admin/admin đăng nhập được', async t => {
    await t
        .typeText(Selector('#form-username'), 'admin', { replace: true, paste: true })
        .typeText(Selector('#form-password'), 'admin', { replace: true, paste: true })
        .click(Selector('body > div > form > div.form-actions > button'));
    const href = await getHref();
    console.log('    URL sau khi đăng nhập:', href);
    console.log('    User-Agent:', await ClientFunction(() => navigator.userAgent)());
    await t.expect(href).notContains('AuthController', 'Vẫn ở trang đăng nhập: đăng nhập thất bại');
});
