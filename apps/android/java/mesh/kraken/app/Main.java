package mesh.kraken.app;

import android.annotation.SuppressLint;
import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Uma tela só: mostra o próximo passo do preparo e, com o servidor no ar, o painel. */
public final class Main extends Activity {
    private static final String PANEL = "http://127.0.0.1:8765";
    private static final Pattern ENTRY = Pattern.compile("http://127\\.0\\.0\\.1:8765/\\?token=[A-Za-z0-9_-]{20,100}");
    private static final int ICE = 0xffe8f0e9, QUIET = 0xffa5ada7, ACID = 0xff9cff45, OBSIDIAN = 0xff080d0b;
    private static final int SURFACE = 0xf00b1a16, LINE = 0xff2a4a40, CYAN = 0xff52d9d2, AMBER = 0xffffb454;

    private final Handler main = new Handler(Looper.getMainLooper());
    private FrameLayout root;
    private WebView web;
    private ValueCallback<Uri[]> chooser;
    private PermissionRequest lens;
    private String wanted = "";
    private String entry;
    private int refused;
    private boolean repair;
    private int round;
    private boolean installing;
    private boolean updating;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        root = new FrameLayout(this);
        root.setBackgroundColor(OBSIDIAN);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED; // senão o painel soma a mesma margem outra vez
            }
            return insets;
        });
        if (Build.VERSION.SDK_INT < 30) root.setFitsSystemWindows(true);
        setContentView(root);
        aim(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        aim(intent);
        if (web != null && entry == null && !wanted.isEmpty()) web.loadUrl(PANEL + "/#" + wanted);
    }

    /**
     * Os atalhos do ícone levam a uma parte do painel; nome fora da lista não leva a lugar nenhum.
     * `entrada` é o endereço que o Termux mostra em `ryx app open`: só vale o deste aparelho.
     */
    private void aim(Intent intent) {
        String action = intent == null || intent.getAction() == null ? "" : intent.getAction();
        wanted = action.matches("mesh\\.kraken\\.app\\.(loja|agentes|ia)") ? action.substring(16) : "";
        String url = intent == null ? null : intent.getStringExtra("entrada");
        repair = action.equals("mesh.kraken.app.preparar");
        entry = url != null && ENTRY.matcher(url).matches() ? url : null;
        if (intent != null && intent.getBooleanExtra("preparado", false)) remember("preparado");
    }

    @Override
    protected void onResume() {
        super.onResume();
        Prepare.changed = this::showProgress;
        if (web != null) web.onResume();
        if (entry != null) {
            String url = entry;
            entry = null; // vale uma vez
            installing = false;
            round++;
            open(url);
        } else if (repair) {
            repair = false;
            round++;
            askPrepare(null);
        } else if (Prepare.running || Prepare.error != null) {
            round++;
            showProgress();
        } else if (!installing) {
            look();
        }
    }

    @Override
    protected void onPause() {
        Prepare.changed = null;
        if (web != null) web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        round++;
        if (web != null) web.destroy();
        super.onDestroy();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    // ---- o que falta --------------------------------------------------------------------------

    /** Descobre onde estamos. Cada volta tem um número: resposta de volta velha é ignorada. */
    private void look() {
        final int mine = ++round;
        if (web == null) step(0, "Procurando o servidor…", null, null, null);
        probe(code -> {
            if (mine != round || isFinishing()) return;
            if (!updating && knows("preparado") && Termux.allowed(this) && Prepare.stale(this)) {
                updating = true; // uma vez por abertura, dê certo ou não
                Prepare.start(this);
            } else if (code == 200) open(PANEL + "/" + (wanted.isEmpty() ? "" : "#" + wanted));
            else if (!Termux.installed(this)) askTermux();
            else if (!Termux.allowed(this)) askPermission();
            else if (!knows("preparado")) askPrepare(null); // antes disso o Termux só devolveria um aviso
            else if (code == 401) enter(mine);
            else start(mine);
        });
    }

    private boolean knows(String what) {
        return getSharedPreferences("app", Context.MODE_PRIVATE).getBoolean(what, false);
    }

    private void remember(String what) {
        getSharedPreferences("app", Context.MODE_PRIVATE).edit().putBoolean(what, true).apply();
    }

    private interface Code {
        void got(int code);
    }

    /** 200: entrou. 401: no ar, falta entrar. Outro: fora do ar. */
    private void probe(Code then) {
        String cookie = CookieManager.getInstance().getCookie(PANEL);
        new Thread(() -> {
            int code = 0;
            try {
                HttpURLConnection net = (HttpURLConnection) new URL(PANEL + "/").openConnection();
                net.setConnectTimeout(2000);
                net.setReadTimeout(6000);
                net.setInstanceFollowRedirects(false);
                if (cookie != null) net.setRequestProperty("Cookie", cookie);
                code = net.getResponseCode();
                net.disconnect();
            } catch (IOException e) {
                // fora do ar
            }
            int found = code;
            main.post(() -> then.got(found));
        }, "sonda").start();
    }

    private void askTermux() {
        step(1, "Este celular vira o seu servidor",
                "O motor é o Termux, um app livre. Baixo do endereço oficial dele, confiro o arquivo e o Android pergunta antes de instalar.",
                "Baixar e instalar o Termux", this::getTermux);
        link("Prefiro baixar na F-Droid", () -> visit(Uri.parse("https://f-droid.org/packages/com.termux/")));
    }

    private void getTermux() {
        if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
            Toast.makeText(this, "Ligue a permissão para o Kraken e volte", Toast.LENGTH_LONG).show();
            settings(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
            return;
        }
        installing = true;
        round++;
        step(1, "Baixando o Termux", "São uns 33 MB. Pode deixar esta tela aberta.", null, null);
        TextView count = text("0%", 34, ACID, true);
        body().addView(count);
        Engine.install(this, new Engine.News() {
            @Override
            public void progress(int percent) {
                count.setText(percent + "%");
                if (percent >= 99) installing = false; // daqui em diante quem fala é o Android
            }

            @Override
            public void error(String text) {
                installing = false;
                askTermux();
                warn(text);
            }
        });
    }

    private void askPermission() {
        step(2, "Deixe o Kraken ligar o servidor",
                "Com esta permissão você nunca mais digita comando: tocar no ícone já liga e abre o painel.",
                "Permitir", () -> requestPermissions(new String[] {Termux.PERMISSION}, 7));
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] names, int[] answers) {
        if (request == 13) {
            PermissionRequest ask = lens;
            lens = null;
            if (ask == null) return;
            if (answers.length == 1 && answers[0] == PackageManager.PERMISSION_GRANTED) ask.grant(ask.getResources());
            else ask.deny();
            return;
        }
        if (Termux.allowed(this)) {
            look();
            return;
        }
        askPermission();
        warn("O Android não deu a permissão. Se a pergunta não apareceu, ligue nos ajustes do app, em Permissões.");
        link("Abrir os ajustes do Kraken", () -> settings(new Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()))));
    }

    /** Um botão: o Android pergunta pela pasta do Termux, e daí em diante é sozinho. */
    private void askPrepare(String why) {
        step(3, "Preparar o servidor",
                "Toque em Preparar. O Android mostra a pasta do Termux: escolha Usar esta pasta e depois Permitir. "
                        + "Eu salvo a config, instalo o que falta, confiro e só então abro o painel.",
                "Preparar", () -> {
                    try {
                        startActivityForResult(Prepare.question(), 11);
                    } catch (ActivityNotFoundException e) {
                        warn("Este Android não tem a tela de escolher pasta. Use a opção de colar a linha.");
                    }
                });
        if (why != null && !why.isEmpty()) warn(why);
        link("O Termux nunca foi aberto? Abra uma vez e volte", this::openTermux);
        link("Prefiro colar uma linha no Termux", this::handOver);
    }

    private void folder(Uri tree) {
        if (!Prepare.rightFolder(tree)) {
            askPrepare("Essa não é a pasta do Termux. No menu ☰ do canto, escolha Termux.");
            return;
        }
        try {
            Prepare.config(this, tree);
        } catch (IOException | RuntimeException e) {
            askPrepare("Não consegui salvar a config do Termux. Tente de novo.");
            return;
        }
        remember("preparado");
        Prepare.start(this);
    }

    /** O andamento de verdade: cada linha só acende quando o Termux avisa que terminou aquela parte. */
    private void showProgress() {
        if (Prepare.running) {
            step(3, updating ? "Atualizando o servidor" : "Preparando o servidor", updating
                    ? "Seus arquivos, contas e serviços ficam como estão. Leva menos de um minuto."
                    : "Na primeira vez leva alguns minutos. Pode usar o celular enquanto isso.", null, null);
            for (int i = 0; i < Prepare.STEPS.length; i++) {
                boolean done = i < Prepare.step, now = i == Prepare.step;
                card.addView(text((done ? "✓  " : now ? "→  " : "·   ") + Prepare.STEPS[i], 17, done ? ACID : now ? ICE : QUIET, now));
            }
        } else if (Prepare.error == null) {
            look();
        } else {
            String why = Prepare.error;
            Prepare.error = null;
            if (updating) { // o servidor de antes continua valendo: avisa e entra
                Toast.makeText(this, why.isEmpty() ? "Não consegui atualizar agora" : why, Toast.LENGTH_LONG).show();
                look();
                return;
            }
            askPrepare(why.isEmpty() ? "O Termux não respondeu. Abra o Termux uma vez, espere aparecer o $ e volte." : why);
        }
    }

    private void openTermux() {
        Intent termux = getPackageManager().getLaunchIntentForPackage(Termux.PACKAGE);
        if (termux != null) startActivity(termux);
    }

    private void handOver() {
        try {
            String line = Handoff.line(this);
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Kraken", line));
        } catch (IOException | RuntimeException e) {
            warn("Não consegui preparar a linha. Tente de novo.");
            return;
        }
        openTermux();
    }

    // ---- ligar e entrar -----------------------------------------------------------------------

    private void start(int mine) {
        step(0, "Ligando o servidor…", null, null, null);
        Termux.run(this, 60, (ran, code, out) -> {
            if (mine != round || isFinishing()) return;
            if (ran && code == 0) waitUp(mine, 15);
            else askPrepare(ran ? "O servidor não ligou. Preparar de novo costuma resolver." : null);
        }, "ryx", "app", "install", "--apply", "--yes");
    }

    private void waitUp(int mine, int left) {
        probe(code -> {
            if (mine != round || isFinishing()) return;
            if (code == 401) enter(mine);
            else if (code == 200) look();
            else if (left > 0) main.postDelayed(() -> waitUp(mine, left - 1), 1000);
            else askPrepare("O servidor foi ligado, mas não respondeu.");
        });
    }

    /** O servidor escreve um endereço que vale uma vez. Só o deste aparelho é aceito. */
    private void enter(int mine) {
        if (web == null) step(0, "Entrando…", null, null, null);
        Termux.run(this, 30, (ran, code, out) -> {
            if (mine != round || isFinishing()) return;
            Matcher found = ENTRY.matcher(out);
            if (ran && code == 0 && found.find()) open(found.group() + (wanted.isEmpty() ? "" : "#" + wanted));
            else askPrepare(null);
        }, "ryx", "app", "open");
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void open(String url) {
        if (web != null) {
            if (url.contains("token=")) web.loadUrl(url);
            return;
        }
        root.removeAllViews();
        web = new WebView(this);
        web.setBackgroundColor(OBSIDIAN);
        WebSettings set = web.getSettings();
        set.setJavaScriptEnabled(true);
        set.setDomStorageEnabled(true);
        set.setUserAgentString(set.getUserAgentString() + " KrakenApp/1");
        set.setAllowFileAccess(false);
        set.setAllowContentAccess(false);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest ask) {
                if (ask.getUrl().toString().startsWith(PANEL + "/")) return false;
                if ("kraken".equals(ask.getUrl().getScheme())) {
                    if (ask.isForMainFrame() && ask.hasGesture()) program(ask.getUrl());
                    return true;
                }
                visit(ask.getUrl()); // site de fora abre no navegador, longe da sessão do painel
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest ask, WebResourceError error) {
                if (ask.isForMainFrame()) main.post(Main.this::lost);
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest ask, WebResourceResponse reply) {
                // endereço usado ou sessão encerrada: entra de novo, sem insistir para sempre
                if (ask.isForMainFrame() && ++refused <= 3) main.post(Main.this::lost);
            }

            @Override
            public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
                main.post(Main.this::lost);
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            /** Só a câmera, e só para o painel: nenhuma outra página nem outro pedido passa. */
            @Override
            public void onPermissionRequest(PermissionRequest ask) {
                String[] wants = ask.getResources();
                boolean ours = PANEL.equals(ask.getOrigin().toString().replaceAll("/$", ""));
                if (!ours || wants.length != 1 || !PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(wants[0])) {
                    ask.deny();
                } else if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    ask.grant(wants);
                } else {
                    if (lens != null) lens.deny();
                    lens = ask;
                    requestPermissions(new String[] {Manifest.permission.CAMERA}, 13);
                }
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> back, FileChooserParams want) {
                if (chooser != null) chooser.onReceiveValue(null);
                chooser = back;
                try {
                    startActivityForResult(want.createIntent(), 9);
                } catch (ActivityNotFoundException e) {
                    chooser = null;
                    return false;
                }
                return true;
            }
        });
        web.setDownloadListener((from, agent, disposition, type, size) -> save(from, disposition, type));
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        web.loadUrl(url);
        if (url.contains("token=")) main.postDelayed(this::battery, 4000);
    }

    /** O servidor saiu do ar com o painel aberto: volta ao começo, que sabe religar. */
    private void lost() {
        if (web == null) return;
        root.removeAllViews();
        web.destroy();
        web = null;
        look();
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == 11) {
            if (result == RESULT_OK && data != null) folder(data.getData());
            return;
        }
        if (request != 9 || chooser == null) return;
        chooser.onReceiveValue(files(result, data));
        chooser = null;
    }

    /** O Android só devolve o primeiro quando a pessoa escolhe vários; os outros vêm no ClipData. */
    private static Uri[] files(int result, Intent data) {
        ClipData many = result == RESULT_OK && data != null ? data.getClipData() : null;
        if (many == null) return WebChromeClient.FileChooserParams.parseResult(result, data);
        Uri[] all = new Uri[many.getItemCount()];
        for (int i = 0; i < all.length; i++) all[i] = many.getItemAt(i).getUri();
        return all;
    }

    private void save(String from, String disposition, String type) {
        if (!from.startsWith(PANEL + "/")) return;
        String name = URLUtil.guessFileName(from, disposition, type);
        try {
            DownloadManager.Request ask = new DownloadManager.Request(Uri.parse(from)).setTitle(name)
                    .addRequestHeader("Cookie", CookieManager.getInstance().getCookie(PANEL))
                    .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            if (Build.VERSION.SDK_INT >= 29) ask.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            else ask.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, name);
            getSystemService(DownloadManager.class).enqueue(ask);
            Toast.makeText(this, "Baixando " + name, Toast.LENGTH_SHORT).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, "Não consegui baixar " + name, Toast.LENGTH_LONG).show();
        }
    }

    /** Sem isto o Android desliga o servidor com a tela apagada. Pergunta uma vez só. */
    private void battery() {
        PowerManager power = getSystemService(PowerManager.class);
        if (isFinishing() || power.isIgnoringBatteryOptimizations(Termux.PACKAGE) || knows("bateria")) return;
        remember("bateria");
        new android.app.AlertDialog.Builder(this).setTitle("Servidor sempre ligado")
                .setMessage("O Android desliga apps para poupar bateria. Nos ajustes do Termux, abra Bateria e escolha Sem restrições.")
                .setPositiveButton("Abrir os ajustes", (box, which) -> settings(new Intent(
                        Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + Termux.PACKAGE))))
                .setNegativeButton("Agora não", null).show();
    }

    /** Só estes dois pedidos, e só com nome de programa: o ryx confere o nome na lista dele. */
    private void program(Uri ask) {
        String name = ask.getLastPathSegment();
        boolean login = "entrar".equals(ask.getHost());
        if (name == null || !name.matches("[a-z]{2,16}") || !(login || "abrir".equals(ask.getHost()))) return;
        boolean asked = login
                ? Termux.show(this, "ryx", "accounts", "login", name, "--apply", "--yes")
                : Termux.show(this, "ryx", "accounts", "open", name);
        Intent termux = getPackageManager().getLaunchIntentForPackage(Termux.PACKAGE);
        if (asked && termux != null) settings(termux);
        else Toast.makeText(this, "O Termux não respondeu", Toast.LENGTH_LONG).show();
    }

    private void visit(Uri uri) {
        if (!"https".equals(uri.getScheme())) return;
        settings(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
    }

    private void settings(Intent intent) {
        try {
            startActivity(intent);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Este aparelho não tem como abrir isso", Toast.LENGTH_LONG).show();
        }
    }

    // ---- desenho ------------------------------------------------------------------------------

    private LinearLayout card;

    private LinearLayout body() {
        return card;
    }

    /** `number` 0 é só espera; 1 a 3 são os passos do preparo. */
    private void step(int number, String title, String text, String button, Runnable act) {
        if (web != null) {
            root.removeAllViews();
            web.destroy();
            web = null;
        }
        root.removeAllViews();
        ImageView kraken = new ImageView(this);
        kraken.setImageResource(R.drawable.fundo);
        kraken.setScaleType(ImageView.ScaleType.CENTER_CROP);
        kraken.setAlpha(number == 0 ? .75f : .5f);
        root.addView(kraken, new FrameLayout.LayoutParams(-1, -1));

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setGravity(Gravity.BOTTOM);
        page.setPadding(dp(20), dp(24), dp(20), dp(24));
        TextView name = text("KRAKEN MESH", 15, ACID, true);
        name.setLetterSpacing(.12f);
        page.addView(name);
        View air = new View(this);
        page.addView(air, new LinearLayout.LayoutParams(-1, 0, 1));

        card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        if (number > 0) {
            card.setPadding(dp(20), dp(20), dp(20), dp(20));
            card.setBackground(box(SURFACE, LINE));
            card.addView(text("Passo " + number + " de 3", 14, CYAN, false));
        }
        card.addView(text(title, 30, ICE, true));
        if (text != null) card.addView(text(text, 16, QUIET, false));
        if (button != null) {
            Button press = new Button(this);
            press.setText(button);
            press.setAllCaps(false);
            press.setTextSize(17);
            press.setTextColor(OBSIDIAN);
            press.setTypeface(Typeface.DEFAULT_BOLD);
            press.setStateListAnimator(null);
            press.setBackground(new RippleDrawable(ColorStateList.valueOf(0x40000000), box(ACID, ACID), null));
            press.setOnClickListener(view -> act.run());
            LinearLayout.LayoutParams room = new LinearLayout.LayoutParams(-1, dp(54));
            room.topMargin = dp(18);
            card.addView(press, room);
        }
        LinearLayout.LayoutParams wide = new LinearLayout.LayoutParams(Math.min(dp(520), getResources().getDisplayMetrics().widthPixels - dp(40)), -2);
        page.addView(card, wide);
        scroll.addView(page, new FrameLayout.LayoutParams(-1, -1));
        root.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
    }

    private void warn(String why) {
        TextView shown = text(why, 15, AMBER, false);
        shown.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        card.addView(shown);
    }

    private void link(String label, Runnable act) {
        TextView shown = text(label, 16, CYAN, false);
        shown.setMinHeight(dp(48));
        shown.setGravity(Gravity.CENTER_VERTICAL);
        shown.setClickable(true);
        shown.setFocusable(true);
        shown.setOnClickListener(view -> act.run());
        card.addView(shown);
    }

    private TextView text(String value, int size, int color, boolean tall) {
        TextView shown = new TextView(this);
        shown.setText(value);
        shown.setTextSize(size);
        shown.setTextColor(color);
        shown.setLineSpacing(0, tall ? 1.05f : 1.25f);
        if (tall) shown.setTypeface(Typeface.create("sans-serif-condensed", Typeface.BOLD));
        shown.setPadding(0, dp(6), 0, dp(4));
        return shown;
    }

    private GradientDrawable box(int fill, int line) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(fill);
        shape.setStroke(dp(1), line);
        shape.setCornerRadius(dp(6));
        return shape;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
