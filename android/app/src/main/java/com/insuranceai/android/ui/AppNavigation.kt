package com.insuranceai.android.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.HorizontalDivider
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.ui.unit.dp
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Assessment
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Groups
import androidx.compose.material.icons.outlined.SupportAgent
import androidx.compose.material.icons.outlined.Sync
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.lightColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import com.insuranceai.android.auth.SessionManager
import com.insuranceai.android.auth.AuthenticationAvailability
import com.insuranceai.android.security.AuthenticationGate

private sealed class Route(val value: String, val label: String, val icon: ImageVector? = null) {
    data object Login : Route("login", "로그인")
    data object Customers : Route("customers", "고객", Icons.Outlined.Groups)
    data object Policies : Route("policies", "계약", Icons.Outlined.Description)
    data object Coverage : Route("coverage", "분석", Icons.Outlined.Assessment)
    data object Consultations : Route("consultations", "상담", Icons.Outlined.SupportAgent)
    data object Sync : Route("sync", "동기화", Icons.Outlined.Sync)
}

val LocalAuthenticationResumeId = staticCompositionLocalOf { 0L }

@Composable
fun InsuranceAiApp(
    sessionManager: SessionManager,
    authenticationGate: AuthenticationGate,
    authenticationAvailability: AuthenticationAvailability,
    startAtSync: Boolean = false,
    onSecuritySettings: () -> Unit = {},
    onCredentialAuthenticate: ((onSuccess: () -> Unit, onError: (String) -> Unit) -> Unit)? = null,
    onDownloadUpdate: (String) -> Unit = {},
    onAuthenticate: (onSuccess: () -> Unit, onError: (String) -> Unit) -> Unit
) {
    val navController = rememberNavController()
    val authenticationState by authenticationGate.state.collectAsState()
    var selectedCustomerId by rememberSaveable { mutableStateOf<String?>(null) }
    var showAllPolicies by rememberSaveable { mutableStateOf(false) }
    val context = androidx.compose.ui.platform.LocalContext.current
    val preferences = androidx.compose.runtime.remember(context) { DisplayPreferences(context) }
    var mode by androidx.compose.runtime.remember(preferences) { mutableStateOf(preferences.load()) }
    var settingsOpen by rememberSaveable { mutableStateOf(false) }
    val darkTheme = mode.isDark(isSystemInDarkTheme())
    androidx.compose.runtime.SideEffect {
        (context as? android.app.Activity)?.let { com.insuranceai.android.applySystemBarAppearance(it.window, !darkTheme) }
    }
    MoaTheme(dark = darkTheme) {
        val authenticationPolicy = authenticationUiPolicy(authenticationState.required)
        if (authenticationPolicy.showLockScreen) {
            LaunchedEffect(authenticationState.requestId) { sessionManager.endSession() }
        }
        Box(Modifier.fillMaxSize()) {
            CompositionLocalProvider(LocalAuthenticationResumeId provides authenticationState.resumeId) {
                val bottomRoutes = listOf(Route.Customers, Route.Policies, Route.Coverage, Route.Consultations, Route.Sync)
                val navBackStackEntry by navController.currentBackStackEntryAsState()
                val currentRoute = navBackStackEntry?.destination?.route
                Scaffold(
                    modifier = Modifier.fillMaxSize(),
                    topBar = { if (currentRoute in bottomRoutes.map { it.value }) Column {
                        MoaBrandHeader(onSettings = { settingsOpen = true })
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    } },
                    bottomBar = {
                        if (currentRoute in bottomRoutes.map { it.value }) {
                            Column {
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                                NavigationBar(containerColor = MaterialTheme.colorScheme.surface, tonalElevation = 0.dp) {
                                    bottomRoutes.forEach { route ->
                                        NavigationBarItem(
                                            selected = currentRoute == route.value,
                                            onClick = { navController.navigate(route.value) { launchSingleTop = true } },
                                            label = { Text(route.label, fontWeight = if (currentRoute == route.value) FontWeight.Bold else FontWeight.Normal) },
                                            icon = { Icon(route.icon!!, contentDescription = route.label, modifier = Modifier.size(20.dp)) },
                                            colors = NavigationBarItemDefaults.colors(
                                                selectedIconColor = MaterialTheme.colorScheme.primary,
                                                selectedTextColor = MaterialTheme.colorScheme.primary,
                                                indicatorColor = Color.Transparent,
                                            ),
                                        )
                                    }
                                }
                            }
                        }
                    }
                ) { padding ->
                    NavHost(
                        navController = navController,
                        startDestination = if (sessionManager.isSessionValid()) {
                            if (startAtSync) Route.Sync.value else Route.Customers.value
                        } else Route.Login.value,
                        modifier = Modifier.padding(padding)
                    ) {
                        composable(Route.Login.value) {
                            LoginScreen(
                                availability = authenticationAvailability,
                                onSecuritySettings = onSecuritySettings,
                                onCredentialAuthenticate = onCredentialAuthenticate?.let { authenticate -> { errorSink ->
                                    authenticate(
                                        { navController.navigate(Route.Customers.value) { popUpTo(Route.Login.value) { inclusive = true } } },
                                        errorSink,
                                    )
                                } },
                                onAuthenticate = { errorSink ->
                                    onAuthenticate(
                                        { navController.navigate(Route.Customers.value) { popUpTo(Route.Login.value) { inclusive = true } } },
                                        errorSink
                                    )
                                }
                            )
                        }
                        composable(Route.Customers.value) {
                            CustomersScreen(
                                selectedCustomerId = selectedCustomerId,
                                onSelectedCustomerChange = { selectedCustomerId = it },
                                onOpenPoliciesForCustomer = { customerId ->
                                    selectedCustomerId = customerId
                                    showAllPolicies = false
                                    navController.navigate(Route.Policies.value) { launchSingleTop = true }
                                },
                                onOpenCoverageForCustomer = { customerId ->
                                    selectedCustomerId = customerId
                                    navController.navigate(Route.Coverage.value) { launchSingleTop = true }
                                },
                                onOpenConsultationsForCustomer = { customerId ->
                                    selectedCustomerId = customerId
                                    navController.navigate(Route.Consultations.value) { launchSingleTop = true }
                                },
                                onOpenSync = { navController.navigate(Route.Sync.value) { launchSingleTop = true } },
                            )
                        }
                        composable(Route.Policies.value) {
                            PoliciesScreen(
                                selectedCustomerId = selectedCustomerId,
                                showAllPolicies = showAllPolicies,
                                onSelectCustomer = {
                                    selectedCustomerId = it
                                    showAllPolicies = false
                                },
                                onChooseCustomer = {
                                    selectedCustomerId = null
                                    showAllPolicies = false
                                },
                                onShowAll = {
                                    selectedCustomerId = null
                                    showAllPolicies = true
                                },
                            )
                        }
                        composable(Route.Coverage.value) { CoverageAnalysisScreen(selectedCustomerId = selectedCustomerId) }
                        composable(Route.Consultations.value) { ConsultationsScreen(selectedCustomerId = selectedCustomerId) }
                        composable(Route.Sync.value) { SyncScreen(onAuthenticate = onAuthenticate) }
                    }
                }
            }
            if (settingsOpen && !authenticationPolicy.showLockScreen) {
                AppSettingsDialog(mode, { value -> preferences.save(value); mode = value },
                    checkVersion = { com.insuranceai.android.UpdateChecker(context).publishedVersion() },
                    onDownload = onDownloadUpdate, onClose = { settingsOpen = false })
            }
            if (authenticationPolicy.showLockScreen) {
                Surface(Modifier.fillMaxSize().safeDrawingPadding(), color = MaterialTheme.colorScheme.background) {
                    LoginScreen(
                        availability = authenticationAvailability,
                        onSecuritySettings = onSecuritySettings,
                        onCredentialAuthenticate = onCredentialAuthenticate?.let { authenticate -> { errorSink -> authenticate({}, errorSink) } },
                        onAuthenticate = { errorSink -> onAuthenticate({}, errorSink) },
                    )
                }
            }
        }
    }
}
