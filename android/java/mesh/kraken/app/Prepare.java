package mesh.kraken.app;

import android.content.ContentResolver;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * O preparo, sem comando digitado: salva a config do Termux e manda ele instalar o resto.
 * Fica fora da tela de propósito: sair do app e voltar não perde o andamento.
 */
final class Prepare {
    static final String[] STEPS = {
        "Config salva", "Programas do servidor", "Kraken conferido e instalado", "Servidor ligado", "Pronto para abrir",
    };
    static final String HOME = "/data/data/com.termux/files/home";
    private static final String DOCS = "com.termux.documents";
    private static final Pattern WHY = Pattern.compile("Parei: ([^\\x1b\\n]{1,300})");
    private static final Pattern KEY = Pattern.compile("^\\s*allow-external-apps\\s*[=:]\\s*(\\S*)\\s*$");

    static volatile int step;
    static volatile boolean running;
    static String error;
    static Runnable changed;

    private Prepare() {}

    /** Abre a tela do Android que pergunta se o Kraken pode mexer na pasta do Termux, já no lugar certo. */
    static Intent question() {
        return new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                .putExtra(DocumentsContract.EXTRA_INITIAL_URI, DocumentsContract.buildRootUri(DOCS, HOME))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
    }

    static boolean rightFolder(Uri tree) {
        return tree != null && DOCS.equals(tree.getAuthority()) && HOME.equals(DocumentsContract.getTreeDocumentId(tree));
    }

    /** O texto novo, ou null se já está como precisa. O que a pessoa escreveu ali continua. */
    static String edited(String old) {
        StringBuilder text = new StringBuilder();
        boolean good = false;
        for (String line : old.split("\n")) {
            Matcher found = KEY.matcher(line);
            if (!found.matches()) text.append(line).append('\n');
            else good = "true".equals(found.group(1)); // como no Termux, vale a última
        }
        if (good) return null;
        String kept = old.trim().isEmpty() ? "" : text.toString();
        return kept + "allow-external-apps = true\n";
    }

    /** Só mexe em .termux/termux.properties, e guarda uma cópia do que havia. */
    static void config(Context ctx, Uri tree) throws IOException {
        ContentResolver files = ctx.getContentResolver();
        String folder = HOME + "/.termux", file = folder + "/termux.properties";
        if (!there(files, tree, folder)) create(files, tree, HOME, Document.MIME_TYPE_DIR, ".termux");
        String old = there(files, tree, file) ? read(files, at(tree, file)) : null;
        String fresh = edited(old == null ? "" : old);
        if (fresh == null) return;
        if (old == null) {
            create(files, tree, folder, "text/plain", "termux.properties");
        } else if (!there(files, tree, file + ".antes-do-kraken")) {
            create(files, tree, folder, "text/plain", "termux.properties.antes-do-kraken");
            write(files, at(tree, file + ".antes-do-kraken"), old);
        }
        write(files, at(tree, file), fresh);
        if (!fresh.equals(read(files, at(tree, file)))) throw new IOException("a config não ficou como devia");
    }

    private static Uri at(Uri tree, String path) {
        return DocumentsContract.buildDocumentUriUsingTree(tree, path);
    }

    private static boolean there(ContentResolver files, Uri tree, String path) {
        String parent = path.substring(0, path.lastIndexOf('/'));
        Uri inside = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parent);
        try (Cursor list = files.query(inside, new String[] {Document.COLUMN_DOCUMENT_ID}, null, null, null)) {
            int column = list == null ? -1 : list.getColumnIndex(Document.COLUMN_DOCUMENT_ID);
            while (column >= 0 && list.moveToNext()) if (path.equals(list.getString(column))) return true;
        }
        return false;
    }

    private static void create(ContentResolver files, Uri tree, String in, String type, String name) throws IOException {
        Uri made = DocumentsContract.createDocument(files, at(tree, in), type, name);
        if (made == null || !(in + "/" + name).equals(DocumentsContract.getDocumentId(made))) throw new IOException(name);
    }

    private static String read(ContentResolver files, Uri from) throws IOException {
        try (InputStream in = files.openInputStream(from)) {
            if (in == null) throw new IOException("sem leitura");
            ByteArrayOutputStream all = new ByteArrayOutputStream();
            byte[] part = new byte[8192];
            for (int n; (n = in.read(part)) > 0; ) {
                all.write(part, 0, n);
                if (all.size() > 1 << 20) throw new IOException("arquivo grande demais");
            }
            return all.toString("UTF-8");
        }
    }

    private static void write(ContentResolver files, Uri to, String text) throws IOException {
        try (OutputStream out = files.openOutputStream(to, "wt")) {
            if (out == null) throw new IOException("sem gravação");
            out.write(text.getBytes(StandardCharsets.UTF_8));
        }
    }

    /** Instala tudo pelo Termux, em segundo plano. Quem conta o andamento é o próprio script. */
    static void start(Context ctx) {
        if (running) return;
        Context app = ctx.getApplicationContext();
        error = null;
        step = 1;
        String line;
        try {
            line = Handoff.line(app);
        } catch (IOException | RuntimeException e) {
            finish("Não consegui começar. Tente de novo.");
            return;
        }
        running = true;
        tell();
        Termux.run(app, 20 * 60, (ran, code, out) -> {
            if (ran) done(app);
            if (ran && code == 0) {
                step = STEPS.length;
                finish(null);
                return;
            }
            Matcher why = WHY.matcher(out);
            if (why.find()) finish(why.group(1));
            else finish(ran ? "O Termux parou no meio. Tente de novo." : "");
        }, "sh", "-c", line);
    }

    /**
     * O servidor ainda é o de um app mais velho? Vale uma tentativa por versão: se a nova não subir,
     * o script volta para a anterior, e insistir a cada abertura só derrubaria o painel.
     */
    static boolean stale(Context app) {
        try {
            return !running && !Handoff.version(app).equals(notes(app).getString("versao", ""));
        } catch (IOException e) {
            return false;
        }
    }

    private static void done(Context app) {
        try {
            notes(app).edit().putString("versao", Handoff.version(app)).apply();
        } catch (IOException e) {
            // fica para a próxima abertura
        }
    }

    private static SharedPreferences notes(Context app) {
        return app.getSharedPreferences("app", Context.MODE_PRIVATE);
    }

    /** `why` vazio: o Termux nem começou. */
    private static void finish(String why) {
        running = false;
        error = why;
        tell();
    }

    static void tell() {
        if (changed != null) changed.run();
    }
}
