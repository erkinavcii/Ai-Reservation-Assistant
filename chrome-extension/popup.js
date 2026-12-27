// Sahibinden AI Rezervasyon Entegrasyonu - Popup Script

document.addEventListener('DOMContentLoaded', () => {
    const activeToggle = document.getElementById('bot-active-toggle');
    const backendUrlInput = document.getElementById('backend-url');
    const apiKeyInput = document.getElementById('api-key');
    const btnSave = document.getElementById('btn-save');
    const statusText = document.getElementById('status-text');

    // Kayıtlı ayarları yükle
    chrome.storage.local.get(['isBotActive', 'backendUrl', 'apiKey'], (result) => {
        if (result.isBotActive !== undefined) {
            activeToggle.checked = result.isBotActive;
        } else {
            activeToggle.checked = true; // Varsayılan aktif
        }

        backendUrlInput.value = result.backendUrl || 'http://localhost:8000/chat';
        apiKeyInput.value = result.apiKey || '';
    });

    // Ayarları kaydet
    btnSave.addEventListener('click', () => {
        const isBotActive = activeToggle.checked;
        const backendUrl = backendUrlInput.value.trim();
        const apiKey = apiKeyInput.value.trim();

        chrome.storage.local.set({
            isBotActive,
            backendUrl,
            apiKey
        }, () => {
            statusText.innerText = '✓ Ayarlar başarıyla kaydedildi!';
            setTimeout(() => {
                statusText.innerText = '';
            }, 2500);

            // Açık olan sahibinden.com mesaj sekmesini bulup ayarların güncellendiğini bildirelim
            chrome.tabs.query({ url: '*://www.sahibinden.com/bana-ozel/mesajlar*' }, (tabs) => {
                tabs.forEach(tab => {
                    chrome.tabs.reload(tab.id); // Ayarların taze yüklenmesi için sayfayı yenile
                });
            });
        });
    });
});
