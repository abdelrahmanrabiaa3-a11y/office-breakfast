مشروع Office Breakfast - نسخة EthioDeploy

المتطلبات: حساب GitHub وحساب EthioDeploy.

النشر:
1) ارفع محتويات هذا المجلد إلى جذر مستودع GitHub (وليس ملف ZIP نفسه).
2) سجّل الدخول إلى EthioDeploy باستخدام GitHub وثبّت تطبيق EthioDeploy على المستودع office-breakfast فقط.
3) أنشئ New Project واختر المستودع.
4) من إعدادات المشروع اجعل Start Command: gunicorn app:app
5) من Addons أضف PostgreSQL. ستُضاف DATABASE_URL تلقائياً.
6) من Environment Variables أضف SECRET_KEY بقيمة عشوائية طويلة وسرية، وأضف ADMIN_PASSWORD بكلمة مرور قوية تختارها. لا تشارك القيم دي مع أحد.
7) أعد النشر، ثم افتح رابط الموقع.

بيانات الأدمن الأولية بعد أول تشغيل:
Username: admin
Password: هي القيمة التي وضعتها في ADMIN_PASSWORD. لو لم تضف المتغير، كلمة المرور الافتراضية Admin@12345.

مهم:
- لا ترفع ملف قاعدة بيانات SQLite إلى GitHub.
- لا ترفع أي كلمات مرور أو مفاتيح سرية إلى GitHub؛ ضعها في Environment Variables على EthioDeploy.
- PostgreSQL هو مكان حفظ الطلبات والمستخدمين حتى لا تضيع عند إعادة النشر.
- خطة EthioDeploy المجانية تجعل التطبيق ينام بعد 30 دقيقة بلا زيارات، لكنه يستيقظ عند أول زيارة؛ قاعدة البيانات تظل محفوظة.
