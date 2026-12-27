const messages = {
  en: {
    reconnect: "Reconnect the file in Upload data or use the ABB dataset.",
    received: "Processing your request…",
    context: "Reviewing the conversation context…",
    archive: "Searching indexed ABB sources…",
    draft: "Preparing an answer from the available sources…",
    web: "Checking the official ABB website…",
    verify: "Preparing an answer with source references…",
    unavailable: "The service could not complete your request. Please try again.",
    timeout: "The request timed out. Please try again.",
    busy: "The service is busy. Please try again shortly.",
    quota: "The service is temporarily unavailable. Please try again later.",
    edit: "Edit question",
  },
  ru: {
    reconnect: "Подключите файл заново или выберите базу ABB.",
    received: "Обрабатываем ваш запрос…",
    context: "Учитываем контекст диалога…",
    archive: "Ищем информацию в базе знаний ABB…",
    draft: "Готовим ответ по найденным источникам…",
    web: "Проверяем информацию на официальном сайте ABB…",
    verify: "Готовим ответ со ссылками на источники…",
    unavailable: "Не удалось обработать ваш запрос. Попробуйте ещё раз.",
    timeout: "Время ожидания истекло. Попробуйте ещё раз.",
    busy: "Сервис загружен. Попробуйте немного позже.",
    quota: "Сервис временно недоступен. Попробуйте позже.",
    edit: "Изменить вопрос",
  },
  az: {
    reconnect: "Faylı yenidən qoşun və ya ABB məlumat bazasını seçin.",
    received: "Sorğunuz emal olunur…",
    context: "Söhbətin konteksti nəzərdən keçirilir…",
    archive: "ABB-nin məlumat bazasında axtarış aparılır…",
    draft: "Cavab tapılan mənbələr əsasında hazırlanır…",
    web: "Məlumat ABB-nin rəsmi saytında yoxlanılır…",
    verify: "Cavab mənbələrə istinadlarla hazırlanır…",
    unavailable: "Sorğunuzu tamamlamaq mümkün olmadı. Yenidən cəhd edin.",
    timeout: "Gözləmə vaxtı bitdi. Yenidən cəhd edin.",
    busy: "Xidmət hazırda yüklənib. Bir qədər sonra yenidən cəhd edin.",
    quota: "Xidmət müvəqqəti əlçatan deyil. Daha sonra yenidən cəhd edin.",
    edit: "Sualı redaktə et",
  },
};

export function questionLanguage(question, fallback = "en") {
  if (/\p{Script=Cyrillic}/u.test(question)) return "ru";
  if (/[ƏəŞşİıĞğÇçÖöÜü]/u.test(question)
    || /\b(?:salam|nece|necedir|neye|hansi|hansilar|qeder|depozit|faizi|krediti|komissiya|vezife|haqqinda|melumat|mumkundur|arxivde|azerbaycan|bugun|indi|ucun|varmi|var|nedir)\b/iu.test(question)) return "az";
  if (/\b(?:what|where|when|who|which|how|can|could|would|does|is|are|tell|please|thanks|hello|about|my|the|and)\b/i.test(question)) return "en";
  return fallback;
}

export function progressText(language, key) {
  return messages[language][key];
}
