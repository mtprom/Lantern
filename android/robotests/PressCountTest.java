package @APP_PACKAGE@;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Environment;
import android.os.Looper;
import android.os.Process;
import android.os.storage.StorageManager;
import android.provider.Settings;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;

import java.io.File;
import java.io.FileOutputStream;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowAlertDialog;
import org.robolectric.shadows.ShadowEnvironment;
import org.robolectric.shadows.StorageVolumeBuilder;
import org.robolectric.util.ReflectionHelpers;
import org.robolectric.util.ReflectionHelpers;

/**
 * Plays a user who agrees to everything on the first start and counts what they have to press.
 * Also runs with the Splash of stock Kodi: -Dexpect=stock.
 */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = {24, 31, 34, 37}, shadows = PressCountTest.AllFilesAccess.class)
public class PressCountTest
{
  /** The switch on the settings page. */
  @Implements(Environment.class)
  public static class AllFilesAccess extends ShadowEnvironment
  {
    static boolean sGranted;

    @Implementation(minSdk = 30)
    protected static boolean isExternalStorageManager()
    {
      return sGranted;
    }
  }

  private final List<String> mPresses = new ArrayList<>();
  private android.app.Application mApp;

  @Test
  public void television() throws Exception
  {
    count(true);
  }

  @Test
  public void otherDevice() throws Exception
  {
    count(false);
  }

  private void count(boolean television) throws Exception
  {
    int sdk = Build.VERSION.SDK_INT;
    run(television);
    System.out.println("API " + sdk + (television ? " television: " : " other: ") +
                       mPresses.size() + " " + mPresses);

    int expected = sdk >= 37 ? 1 : 0;
    if ("stock".equals(System.getProperty("expect")))
      expected = sdk >= 37 ? 7 : sdk >= (television ? 33 : 30) ? 5 : 4;
    assertEquals(mPresses.toString(), expected, mPresses.size());
  }

  private void run(boolean television) throws Exception
  {
    mApp = RuntimeEnvironment.getApplication();
    AllFilesAccess.sGranted = false;
    shadowOf(mApp.getPackageManager())
        .setSystemFeature(PackageManager.FEATURE_LEANBACK, television);
    ShadowEnvironment.setExternalStorageState(Environment.MEDIA_MOUNTED);
    shadowOf(mApp.getSystemService(StorageManager.class))
        .addStorageVolume(new StorageVolumeBuilder("primary",
                                                   Environment.getExternalStorageDirectory(),
                                                   "Internal", Process.myUserHandle(),
                                                   Environment.MEDIA_MOUNTED)
                              .setIsPrimary(true)
                              .build());
    File apk = new File(mApp.getCacheDir(), "base.apk");
    try (ZipOutputStream out = new ZipOutputStream(new FileOutputStream(apk)))
    {
      out.putNextEntry(new ZipEntry("assets/file.txt"));
      out.write(1);
      out.closeEntry();
    }
    ReflectionHelpers.setField(ReflectionHelpers.getField(mApp, "mLoadedApk"), "mResDir",
                               apk.getPath());
    try
    {
      ReflectionHelpers.setStaticField(Splash.class, "sUnpacking", null);
    }
    catch (RuntimeException e)
    {
      // Stock has no such field
    }

    ActivityController<Splash> controller =
        Robolectric.buildActivity(Splash.class, new Intent(Intent.ACTION_MAIN)).setup();
    Splash splash = controller.get();
    ShadowActivity shadow = shadowOf(splash);
    ShadowActivity.PermissionsRequest answered = null;

    for (int i = 0; i < 400 && !splash.isFinishing(); ++i)
    {
      Thread.sleep(5);
      shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100));

      AlertDialog dialog = ShadowAlertDialog.getLatestAlertDialog();
      ShadowActivity.PermissionsRequest prompt = shadow.getLastRequestedPermission();
      if (dialog != null && dialog.isShowing())
      {
        Button button = dialog.getButton(AlertDialog.BUTTON_NEUTRAL);
        assertEquals("an error dialog after " + mPresses, View.VISIBLE, button.getVisibility());
        mPresses.add("dialog: " + button.getText());
        button.performClick();
      }
      else if (prompt != null && prompt != answered)
      {
        answered = prompt;
        mPresses.add("prompt: " + Arrays.toString(prompt.requestedPermissions));
        shadowOf(mApp).grantPermissions(prompt.requestedPermissions);
        // Done by the platform before it reports, otherwise it cancels the next request
        ReflectionHelpers.setField(Activity.class, splash, "mHasCurrentPermissionsRequest", false);
        splash.onRequestPermissionsResult(prompt.requestCode, prompt.requestedPermissions,
                                          new int[prompt.requestedPermissions.length]);
      }

      Intent next = shadow.peekNextStartedActivity();
      if (next != null &&
          Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION.equals(next.getAction()))
      {
        shadow.getNextStartedActivity();
        mPresses.add("settings: allow");
        mPresses.add("settings: back");
        AllFilesAccess.sGranted = true;
        shadow.receiveResult(next, 0, null);
      }
      else if (next != null && next.getComponent() == null)
        shadow.getNextStartedActivity(); // the permission dialog itself

      if ((splash.getWindow().getAttributes().flags &
           WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE) != 0)
        controller.windowFocusChanged(false);
    }
    assertTrue("did not start: " + mPresses, splash.isFinishing());
    assertEquals(Main.class.getName(),
                 shadow.getNextStartedActivity().getComponent().getClassName());
  }
}
