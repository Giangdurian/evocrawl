// Smoke test: the bundled TestCafe 1.13 with headless Chrome can log in to Kanboard.
// Same selectors as utils-evo/login.js (APPNAME == 'kanboard').
import { Selector, ClientFunction } from 'testcafe';

const URL = process.env.KANBOARD_URL || 'http://localhost:8300/';
const getHref = ClientFunction(() => window.location.href);

fixture('Smoke: Kanboard login via TestCafe').page(URL);

test('admin/admin can log in', async t => {
    await t
        .typeText(Selector('#form-username'), 'admin', { replace: true, paste: true })
        .typeText(Selector('#form-password'), 'admin', { replace: true, paste: true })
        .click(Selector('body > div > form > div.form-actions > button'));
    const href = await getHref();
    console.log('    URL after login:', href);
    console.log('    User-Agent:', await ClientFunction(() => navigator.userAgent)());
    await t.expect(href).notContains('AuthController', 'Still on the login page: login failed');
});
