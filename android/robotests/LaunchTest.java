package @APP_PACKAGE@;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.net.Uri;
import android.os.Environment;
import android.os.Looper;
import android.os.Process;
import android.os.storage.StorageManager;
import android.provider.Settings;
import android.util.Base64;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Duration;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowAlertDialog;
import org.robolectric.shadows.ShadowEnvironment;
import org.robolectric.shadows.ShadowToast;
import org.robolectric.shadows.StorageVolumeBuilder;
import org.robolectric.util.ReflectionHelpers;

/** Runs the activities against the real framework code of several Android versions. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = {24, 31, 34, 37})
public class LaunchTest
{
  private static final String PROFILE = "{\"version\": 1, \"sources\": []}";

  private android.app.Application mApp;
  private File mPackage;

  @Before
  public void setUp() throws Exception
  {
    mApp = RuntimeEnvironment.getApplication();
    ShadowEnvironment.setExternalStorageState(Environment.MEDIA_MOUNTED);
    shadowOf(mApp.getSystemService(StorageManager.class))
        .addStorageVolume(new StorageVolumeBuilder("primary",
                                                   Environment.getExternalStorageDirectory(),
                                                   "Internal", Process.myUserHandle(),
                                                   Environment.MEDIA_MOUNTED)
                              .setIsPrimary(true)
                              .build());
    // Left over from the previous test, which counts as the same process
    ReflectionHelpers.setStaticField(Splash.class, "sUnpacking", null);

    mPackage = new File(mApp.getCacheDir(), "base.apk");
    writePackage("one");
  }

  private void writePackage(String content) throws Exception
  {
    try (ZipOutputStream out = new ZipOutputStream(new FileOutputStream(mPackage)))
    {
      out.putNextEntry(new ZipEntry("assets/system/file.txt"));
      out.write(content.getBytes(StandardCharsets.UTF_8));
      out.closeEntry();
    }
    shadowOf(mApp.getPackageManager())
        .getInternalMutablePackageInfo(mApp.getPackageName())
        .lastUpdateTime += 1000;
    // What getPackageResourcePath returns
    Object loadedApk = ReflectionHelpers.getField(mApp, "mLoadedApk");
    ReflectionHelpers.setField(loadedApk, "mResDir", mPackage.getPath());
  }

  private static ActivityController<Splash> start()
  {
    return Robolectric.buildActivity(Splash.class, new Intent(Intent.ACTION_MAIN)).setup();
  }

  /** Lets the unpacking thread and the main thread get on. */
  private static void work(ActivityController<Splash> splash) throws Exception
  {
    for (int i = 0; i < 100 && !splash.get().isFinishing(); ++i)
    {
      Thread.sleep(10);
      shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));
      // Splash hands over once its window has lost the focus
      if (shadowOf(splash.get().getWindow()).getFlag(
              android.view.WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE))
        splash.windowFocusChanged(false);
    }
  }

  private static ShadowActivity.PermissionsRequest prompt(Splash splash)
  {
    return shadowOf(splash).getLastRequestedPermission();
  }

  private void assertStartsMain(Splash splash) throws Exception
  {
    Intent next = shadowOf(splash).getNextStartedActivity();
    // The permission dialog is an activity as well
    while (next != null && next.getComponent() == null)
      next = shadowOf(splash).getNextStartedActivity();
    assertNotNull("Main was not started", next);
    assertEquals(Main.class.getName(), next.getComponent().getClassName());
    assertTrue(splash.isFinishing());
    File file = new File(mApp.getFilesDir(), "apk/assets/system/file.txt");
    assertTrue(file.exists());
  }

  @Test
  @Config(sdk = {24, 31, 34})
  public void firstStartAsksNothing() throws Exception
  {
    ActivityController<Splash> splash = start();
    work(splash);
    assertNull(prompt(splash.get()));
    assertNull(ShadowAlertDialog.getLatestAlertDialog());
    assertStartsMain(splash.get());
  }

  @Test
  @Config(sdk = 37)
  public void firstStartAsksForTheLocalNetworkOnly() throws Exception
  {
    ActivityController<Splash> splash = start();
    work(splash);
    assertArrayEquals(new String[] {Manifest.permission.ACCESS_LOCAL_NETWORK},
                      prompt(splash.get()).requestedPermissions);
    assertNull(ShadowAlertDialog.getLatestAlertDialog());
    assertFalse("waits for the answer", splash.get().isFinishing());
    assertTrue("but unpacks meanwhile",
               new File(mApp.getFilesDir(), "apk/assets/system/file.txt").exists());

    answer(splash.get(), android.content.pm.PackageManager.PERMISSION_GRANTED);
    work(splash);
    assertStartsMain(splash.get());
  }

  private static void answer(Splash splash, int... results)
  {
    ShadowActivity.PermissionsRequest request = prompt(splash);
    splash.onRequestPermissionsResult(
        request.requestCode, results.length == 0 ? new String[0] : request.requestedPermissions,
        results);
  }

  @Test
  @Config(sdk = 37)
  public void refusedNetworkDoesNotStopIt() throws Exception
  {
    for (int i = 0; i < 2; ++i)
    {
      ActivityController<Splash> splash = start();
      work(splash);
      assertNotNull("start " + i, prompt(splash.get()));
      answer(splash.get(), android.content.pm.PackageManager.PERMISSION_DENIED);
      work(splash);
      assertNull(ShadowAlertDialog.getLatestAlertDialog());
      assertStartsMain(splash.get());
    }
    ActivityController<Splash> third = start();
    work(third);
    assertNull("not a third time", prompt(third.get()));
    assertStartsMain(third.get());
  }

  @Test
  @Config(sdk = 37)
  public void dismissedPromptComesBack() throws Exception
  {
    for (int i = 0; i < 4; ++i)
    {
      ActivityController<Splash> splash = start();
      work(splash);
      assertNotNull("start " + i, prompt(splash.get()));
      answer(splash.get());
      work(splash);
      assertStartsMain(splash.get());
    }
  }

  @Test
  @Config(sdk = {24, 34})
  public void updateReplacesTheAssets() throws Exception
  {
    work(start());
    writePackage("two");
    ActivityController<Splash> splash = start();
    work(splash);
    assertStartsMain(splash.get());
    assertEquals("two", new String(Files.readAllBytes(
                            new File(mApp.getFilesDir(), "apk/assets/system/file.txt").toPath())));
  }

  @Test
  @Config(sdk = {24, 34})
  public void errorOffersAnotherTry() throws Exception
  {
    byte[] good = Files.readAllBytes(mPackage.toPath());
    // The window reads its theme from the same package. Kept, so that the platform has it loaded
    Activity loaded = Robolectric.buildActivity(Activity.class).setup().get();
    Files.write(mPackage.toPath(), new byte[100]);
    ActivityController<Splash> splash = start();
    work(splash);
    AlertDialog dialog = ShadowAlertDialog.getLatestAlertDialog();
    assertNotNull(dialog);
    assertFalse(splash.get().isFinishing());

    Files.write(mPackage.toPath(), good);
    dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
    work(splash);
    assertStartsMain(splash.get());
    assertNotNull(loaded);
  }

  private File inbox()
  {
    return new File(mApp.getExternalFilesDir(""),
                    ".kodi/userdata/addon_data/service.lantern.setup/inbox");
  }

  private SetupActivity setUpWith(Intent intent) throws Exception
  {
    ActivityController<SetupActivity> setup =
        Robolectric.buildActivity(SetupActivity.class, intent).setup();
    for (int i = 0; i < 100 && !setup.get().isFinishing(); ++i)
    {
      Thread.sleep(10);
      shadowOf(Looper.getMainLooper()).idle();
    }
    return setup.get();
  }

  private void assertDelivered(SetupActivity activity) throws Exception
  {
    assertTrue(activity.isFinishing());
    assertArrayEquals(new String[] {"app.untrusted.json"}, inbox().list());
    assertEquals(PROFILE, new String(Files.readAllBytes(
                              new File(inbox(), "app.untrusted.json").toPath())));
    assertEquals(Splash.class.getName(),
                 shadowOf(activity).getNextStartedActivity().getComponent().getClassName());
  }

  private void assertRefused(SetupActivity activity)
  {
    assertTrue(activity.isFinishing());
    assertFalse(new File(inbox(), "app.untrusted.json").exists());
    assertNull(shadowOf(activity).getNextStartedActivity());
    assertNotNull(ShadowToast.getLatestToast());
  }

  @Test
  public void profileInALink() throws Exception
  {
    String encoded = Base64.encodeToString(PROFILE.getBytes(StandardCharsets.UTF_8),
                                           Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
    Intent intent =
        new Intent(Intent.ACTION_VIEW, Uri.parse("lantern://setup?profile=" + encoded));
    assertEquals(SetupActivity.class.getName(), resolve(intent));
    assertDelivered(setUpWith(intent));
  }

  @Test
  public void profileInAFile() throws Exception
  {
    Uri uri = Uri.parse("content://com.example.files/1");
    shadowOf(mApp.getContentResolver())
        .registerInputStream(uri, new ByteArrayInputStream(PROFILE.getBytes("UTF-8")));
    Intent intent = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/json");
    assertEquals(SetupActivity.class.getName(), resolve(intent));
    assertDelivered(setUpWith(intent));
  }

  @Test
  public void profileInSharedText() throws Exception
  {
    Intent intent = new Intent(Intent.ACTION_SEND)
                        .setType("application/vnd.lantern.setup+json")
                        .putExtra(Intent.EXTRA_TEXT, PROFILE);
    assertEquals(SetupActivity.class.getName(), resolve(intent));
    assertDelivered(setUpWith(intent));
  }

  private String resolve(Intent intent)
  {
    android.content.pm.ResolveInfo info = mApp.getPackageManager().resolveActivity(intent, 0);
    return info == null ? null : info.activityInfo.name;
  }

  @Test
  public void refusesWhatIsNoProfile() throws Exception
  {
    for (String address : new String[] {
             "lantern://setup", "lantern://setup?profile=!!", "lantern://setup?profile=aGk",
             "file:///data/data/x/secret.json", "http://192.168.0.1/profile.json",
             "content://" + mApp.getPackageName() + ".fileprovider/external/a.json",
             "content://0@" + mApp.getPackageName() + ".file/a", "content://com.example/missing"})
      assertRefused(setUpWith(new Intent(Intent.ACTION_VIEW, Uri.parse(address))));
    assertRefused(setUpWith(new Intent(Intent.ACTION_SEND)));
  }

  @Test
  public void mediaLinksStillGoToTheLauncherActivity()
  {
    assertEquals(Splash.class.getName(),
                 resolve(new Intent(Intent.ACTION_VIEW)
                             .setDataAndType(Uri.parse("content://x/1"), "video/mp4")));
  }
}
